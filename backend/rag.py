import hashlib
import json
import time
import uuid
import urllib.request
from pathlib import Path

from backend.config import OLLAMA_URL, OLLAMA_MODEL
from backend.db import db


def _chunks(text: str, size: int = 900, overlap: int = 120):
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        yield text[start:end]
        if end == len(text):
            break
        start = end - overlap


def index_documents(document_ids: list[str] | None = None) -> dict:
    total = 0
    with db() as con:
        if document_ids:
            placeholders = ",".join("?" for _ in document_ids)
            rows = con.execute(
                f"SELECT id,filename,extracted_text FROM documents WHERE id IN ({placeholders})",
                document_ids,
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT id,filename,extracted_text FROM documents WHERE status='processed'"
            ).fetchall()
        for row in rows:
            con.execute("DELETE FROM chunks WHERE document_id=?", (row["id"],))
            con.execute("DELETE FROM chunks_fts WHERE document_id=?", (row["id"],))
            text = row["extracted_text"] or ""
            chunks = list(_chunks(text))
            for index, chunk_text in enumerate(chunks):
                chunk_id = hashlib.sha1(f"{row['id']}:{index}:{chunk_text}".encode()).hexdigest()
                con.execute(
                    "INSERT OR REPLACE INTO chunks(id,document_id,text,page_number,chunk_index,token_count,model_version)"
                    " VALUES(?,?,?,?,?,?,?)",
                    (chunk_id, row["id"], chunk_text, 1, index,
                     len(chunk_text.split()), "structure-fixed-v1"),
                )
                con.execute(
                    "INSERT INTO chunks_fts(chunk_id,document_id,text,filename) VALUES(?,?,?,?)",
                    (chunk_id, row["id"], chunk_text, row["filename"]),
                )
                total += 1
    return {"indexed_chunks": total, "documents": len(rows)}


def index_documents_with_progress(document_ids: list[str], job_id: str) -> dict:
    total = 0
    from backend.db import db
    with db() as con:
        placeholders = ",".join("?" for _ in document_ids)
        rows = con.execute(
            f"SELECT id,filename,extracted_text FROM documents "
            f"WHERE status='processed' AND id IN ({placeholders})",
            document_ids,
        ).fetchall()
        for index, row in enumerate(rows, 1):
            con.execute("DELETE FROM chunks WHERE document_id=?", (row["id"],))
            con.execute("DELETE FROM chunks_fts WHERE document_id=?", (row["id"],))
            text = row["extracted_text"] or ""
            chunks = list(_chunks(text))
            for chunk_index, chunk_text in enumerate(chunks):
                chunk_id = hashlib.sha1(
                    f"{row['id']}:{chunk_index}:{chunk_text}".encode()
                ).hexdigest()
                con.execute(
                    "INSERT OR REPLACE INTO chunks"
                    "(id,document_id,text,page_number,chunk_index,token_count,model_version)"
                    " VALUES(?,?,?,?,?,?,?)",
                    (chunk_id, row["id"], chunk_text, 1, chunk_index,
                     len(chunk_text.split()), "structure-fixed-v1"),
                )
                con.execute(
                    "INSERT INTO chunks_fts(chunk_id,document_id,text,filename) VALUES(?,?,?,?)",
                    (chunk_id, row["id"], chunk_text, row["filename"]),
                )
                total += 1
            con.execute(
                "UPDATE indexing_jobs SET indexed_chunks=?,current_file=?,"
                "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (total, row["filename"], job_id),
            )
    return {"indexed_chunks": total, "documents": len(rows)}


def search(query: str, limit: int = 8, source_folder: str | None = None) -> dict:
    started = time.perf_counter()
    with db() as con:
        fts_query = " OR ".join(
            f'"{part.replace(chr(34), "")}"'
            for part in query.split()
            if part.strip()
        )
        if fts_query:
            rows = con.execute(
                "SELECT chunk_id,document_id,text,filename FROM chunks_fts "
                "WHERE chunks_fts MATCH ? LIMIT ?",
                (fts_query, max(limit * 10, 100)),
            ).fetchall()
        else:
            rows = []
        results = []
        for rank, row in enumerate(rows, 1):
            doc = con.execute(
                "SELECT source_path,filename FROM documents WHERE id=?", (row["document_id"],)
            ).fetchone()
            if source_folder and doc and not str(doc["source_path"]).lower().startswith(
                str(Path(source_folder).expanduser().resolve()).lower()
            ):
                continue
            results.append({
                "chunk_id": row["chunk_id"], "document_id": row["document_id"],
                "text": row["text"], "source_path": doc["source_path"] if doc else None,
                "filename": row["filename"], "page_number": None,
                "score": max(0.01, 1.0 - rank * 0.08), "rank": rank, "method": "fts5",
            })
        if not rows:
            words = [word.lower() for word in query.split() if len(word) > 2]
            fallback = con.execute(
                "SELECT c.id,c.document_id,c.text,c.page_number,d.filename,d.source_path "
                "FROM chunks c JOIN documents d ON d.id=c.document_id LIMIT 500"
            ).fetchall()
            scored = []
            for row in fallback:
                if source_folder and not str(row["source_path"]).lower().startswith(
                    str(Path(source_folder).expanduser().resolve()).lower()
                ):
                    continue
                text = row["text"].lower()
                score = sum(1 for word in words if word in text) / max(len(words), 1)
                if score:
                    scored.append({
                        "chunk_id": row["id"], "document_id": row["document_id"],
                        "text": row["text"], "source_path": row["source_path"],
                        "filename": row["filename"], "page_number": row["page_number"],
                        "score": score, "rank": 0, "method": "lexical",
                    })
            results = sorted(scored, key=lambda item: item["score"], reverse=True)[:limit]
    for rank, item in enumerate(results, 1):
        item["rank"] = rank
    return {"results": results, "elapsed_ms": round((time.perf_counter() - started) * 1000, 2)}


def ask(query: str, limit: int = 8, source_folder: str | None = None) -> dict:
    trace_id = str(uuid.uuid4())
    timings = {}
    started = time.perf_counter()
    retrieval = search(query, limit, source_folder)
    timings["retrieval_ms"] = retrieval["elapsed_ms"]
    results = retrieval["results"]
    context = "\n\n".join(
        f"[{i + 1}] {item['filename']} (page {item['page_number'] or 'unknown'}):\n{item['text']}"
        for i, item in enumerate(results)
    )
    prompt = (
        "Answer only from the retrieved context. Cite sources using [1], [2], etc. "
        "If the answer is not in the context, clearly say that it is unavailable.\n\n"
        f"Context:\n{context}\n\nQuestion: {query}"
    )
    answer = None
    status = "success"
    model_started = time.perf_counter()
    try:
        payload = json.dumps({
            "model": OLLAMA_MODEL,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": 0.1},
        }).encode()
        request = urllib.request.Request(
            f"{OLLAMA_URL}/api/generate",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=180) as response:
            answer = json.loads(response.read().decode()).get("response", "")
    except Exception as exc:
        status = "model_error"
        answer = "The local Ollama model is unavailable. Retrieved source excerpts are shown below."
        timings["model_error"] = str(exc)
    timings["generation_ms"] = round((time.perf_counter() - model_started) * 1000, 2)
    timings["total_ms"] = round((time.perf_counter() - started) * 1000, 2)
    citations = [
        {
            "citation": f"[{i + 1}]",
            "document_id": item["document_id"],
            "filename": item["filename"],
            "source_path": item["source_path"],
            "page_number": item["page_number"],
            "chunk_id": item["chunk_id"],
        }
        for i, item in enumerate(results)
    ]
    with db() as con:
        con.execute(
            "INSERT INTO rag_traces(id,query,answer,model,status,duration_ms,prompt,context)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (trace_id, query, answer, OLLAMA_MODEL, status, timings["total_ms"], prompt, context),
        )
        con.executemany(
            "INSERT OR IGNORE INTO rag_events(trace_id,event,timing_ms,payload)"
            " VALUES(?,?,?,?)",
            [
                (trace_id, "retrieval", timings["retrieval_ms"], json.dumps(results)),
                (trace_id, "generation", timings["generation_ms"], json.dumps(citations)),
            ],
        )
        con.executemany(
            "INSERT OR IGNORE INTO retrieval_results(trace_id,chunk_id,score,rank,method)"
            " VALUES(?,?,?,?,?)",
            [(trace_id, item["chunk_id"], item["score"], item["rank"], item["method"])
             for item in results],
        )
    return {
        "trace_id": trace_id, "answer": answer, "citations": citations,
        "retrieved_chunks": results, "timings": timings, "status": status,
    }

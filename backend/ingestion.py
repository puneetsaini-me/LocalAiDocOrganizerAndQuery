from __future__ import annotations

import hashlib
import json
import os
import uuid
import threading
from pathlib import Path
from datetime import date, datetime
from typing import Iterable

from bs4 import BeautifulSoup
from pypdf import PdfReader
from docx import Document as DocxDocument
from openpyxl import load_workbook
from pptx import Presentation

from backend.db import db
from backend.intelligence import classify, extract_year


SUPPORTED = {".pdf", ".docx", ".xlsx", ".pptx", ".txt", ".md", ".html", ".htm", ".csv",
             ".jpg", ".jpeg", ".png", ".bmp", ".tiff"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def extract(path: Path) -> tuple[str, list[dict], dict]:
    suffix = path.suffix.lower()
    pages: list[dict] = []
    text = ""
    metadata: dict = {}
    try:
        if suffix == ".pdf":
            reader = PdfReader(str(path))
            for i, page in enumerate(reader.pages, 1):
                page_text = page.extract_text() or ""
                pages.append({"page_number": i, "text": page_text})
                text += page_text + "\n"
            metadata = {str(k): str(v) for k, v in (reader.metadata or {}).items()}
        elif suffix == ".docx":
            doc = DocxDocument(str(path))
            text = "\n".join(p.text for p in doc.paragraphs)
            pages = [{"page_number": 1, "text": text}]
            metadata = dict(doc.core_properties.__dict__)
            metadata = {k: str(v) for k, v in metadata.items() if k.startswith("_")}
        elif suffix == ".xlsx":
            wb = load_workbook(str(path), data_only=True)
            parts = []
            for ws in wb.worksheets:
                rows = [[
                    "" if value is None else
                    value.date().isoformat() if isinstance(value, datetime) else
                    value.isoformat() if isinstance(value, date) else str(value)
                    for value in row
                ] for row in ws.iter_rows(values_only=True)]
                parts.append(f"Sheet: {ws.title}\n" + "\n".join(" | ".join(row) for row in rows))
            text = "\n\n".join(parts)
            pages = [{"page_number": i, "text": part} for i, part in enumerate(parts, 1)]
        elif suffix == ".pptx":
            prs = Presentation(str(path))
            parts = []
            for i, slide in enumerate(prs.slides, 1):
                slide_text = "\n".join(shape.text for shape in slide.shapes if hasattr(shape, "text"))
                parts.append(slide_text)
                pages.append({"page_number": i, "text": slide_text})
            text = "\n\n".join(parts)
        elif suffix in {".html", ".htm"}:
            text = BeautifulSoup(path.read_text(errors="replace"), "html.parser").get_text("\n")
            pages = [{"page_number": 1, "text": text}]
        elif suffix in {".txt", ".md", ".csv"}:
            text = path.read_text(errors="replace")
            pages = [{"page_number": 1, "text": text}]
        elif suffix in {".jpg", ".jpeg", ".png", ".bmp", ".tiff"}:
            text = "[Image document - OCR required]"
            pages = [{"page_number": 1, "text": text}]
    except Exception as exc:
        raise RuntimeError(f"{type(exc).__name__}: {exc}") from exc
    return text.strip(), pages, metadata


def scan_folder(source: str, progress_callback=None) -> dict:
    root = Path(source).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError("Source folder does not exist")

    job_id = str(uuid.uuid4())
    files = [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED]
    with db() as con:
        con.execute("INSERT INTO indexing_jobs(id,source,status,total,processed) VALUES(?,?,?,?,0)",
                    (job_id, str(root), "running", len(files)))
    processed = 0
    errors = []
    for path in files:
        try:
            digest = sha256_file(path)
            text, pages, metadata = extract(path)
            doc_id = str(uuid.uuid5(uuid.NAMESPACE_URL, str(path.resolve())))
            stat = path.stat()
            category, confidence, classification_reason = classify(text, path.name)
            with db() as con:
                con.execute("""
                INSERT INTO documents(id,source_path,filename,file_type,sha256,size,modified_at,
                                      extracted_text,category,category_confidence,classification_reason,
                                      metadata_json,status)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(source_path) DO UPDATE SET filename=excluded.filename,
                    file_type=excluded.file_type, sha256=excluded.sha256, size=excluded.size,
                    modified_at=excluded.modified_at, extracted_text=excluded.extracted_text,
                    category=excluded.category,category_confidence=excluded.category_confidence,
                    classification_reason=excluded.classification_reason,
                    metadata_json=excluded.metadata_json,status='processed',error=NULL,
                    updated_at=CURRENT_TIMESTAMP
                """, (doc_id, str(path.resolve()), path.name, path.suffix.lstrip(".").lower(),
                      digest, stat.st_size, datetime.fromtimestamp(stat.st_mtime).isoformat(),
                      text, category, confidence, classification_reason,
                      json.dumps(metadata, default=str), "processed"))
                con.execute("DELETE FROM document_pages WHERE document_id=?", (doc_id,))
                con.executemany("INSERT INTO document_pages(document_id,page_number,text) VALUES(?,?,?)",
                                [(doc_id, p["page_number"], p["text"]) for p in pages])
        except Exception as exc:
            errors.append({"path": str(path), "error": str(exc)})
            with db() as con:
                con.execute("""
                INSERT INTO documents(id,source_path,filename,file_type,sha256,size,status,error)
                VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(source_path) DO UPDATE SET status='error',error=excluded.error,
                    updated_at=CURRENT_TIMESTAMP
                """, (str(uuid.uuid4()), str(path.resolve()), path.name,
                      path.suffix.lstrip(".").lower(), sha256_file(path) if path.exists() else "",
                      path.stat().st_size if path.exists() else 0, "error", str(exc)))
        processed += 1
        with db() as con:
            con.execute("UPDATE indexing_jobs SET processed=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (processed, job_id))
        if progress_callback:
            progress_callback(processed, len(files), str(path), len(errors))

    with db() as con:
        con.execute("UPDATE indexing_jobs SET status='completed',error=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (json.dumps(errors), job_id))
    return {"job_id": job_id, "total": len(files), "processed": processed, "errors": errors}


def start_folder_index_job(source: str) -> dict:
    root = Path(source).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError("Source folder does not exist")
    files = [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED]
    job_id = str(uuid.uuid4())
    with db() as con:
        con.execute(
            "INSERT INTO indexing_jobs"
            "(id,source,status,total,processed,indexed_chunks,current_file) "
            "VALUES(?,?,?,?,0,0,NULL)",
            (job_id, str(root), "running", len(files)),
        )

    def run():
        processed = 0
        errors = []
        document_ids = []
        for path in files:
            with db() as con:
                con.execute(
                    "UPDATE indexing_jobs SET current_file=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (path.name, job_id),
                )
            try:
                digest = sha256_file(path)
                text, pages, metadata = extract(path)
                doc_id = str(uuid.uuid5(uuid.NAMESPACE_URL, str(path.resolve())))
                document_ids.append(doc_id)
                stat = path.stat()
                category, confidence, classification_reason = classify(text, path.name)
                with db() as con:
                    con.execute("""
                    INSERT INTO documents(id,source_path,filename,file_type,sha256,size,modified_at,
                                          extracted_text,category,category_confidence,classification_reason,
                                          metadata_json,status)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(source_path) DO UPDATE SET filename=excluded.filename,
                        file_type=excluded.file_type, sha256=excluded.sha256, size=excluded.size,
                        modified_at=excluded.modified_at, extracted_text=excluded.extracted_text,
                        category=excluded.category,category_confidence=excluded.category_confidence,
                        classification_reason=excluded.classification_reason,
                        metadata_json=excluded.metadata_json,status='processed',error=NULL,
                        updated_at=CURRENT_TIMESTAMP
                    """, (
                        doc_id, str(path.resolve()), path.name,
                        path.suffix.lstrip(".").lower(), digest, stat.st_size,
                        datetime.fromtimestamp(stat.st_mtime).isoformat(), text,
                        category, confidence, classification_reason,
                        json.dumps(metadata, default=str), "processed",
                    ))
                    con.execute("DELETE FROM document_pages WHERE document_id=?", (doc_id,))
                    con.executemany(
                        "INSERT INTO document_pages(document_id,page_number,text) VALUES(?,?,?)",
                        [(doc_id, p["page_number"], p["text"]) for p in pages],
                    )
            except Exception as exc:
                errors.append({"path": str(path), "error": str(exc)})
            processed += 1
            with db() as con:
                con.execute(
                    "UPDATE indexing_jobs SET processed=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (processed, job_id),
                )

        if document_ids:
            from backend.rag import index_documents_with_progress
            index_documents_with_progress(document_ids, job_id)

        with db() as con:
            con.execute(
                "UPDATE indexing_jobs SET status='completed',error=?,current_file=NULL,"
                "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (json.dumps(errors), job_id),
            )

    threading.Thread(target=run, daemon=True, name=f"rag-index-{job_id}").start()
    return {"job_id": job_id, "source": str(root), "total": len(files)}


def get_index_job(job_id: str) -> dict:
    with db() as con:
        row = con.execute("SELECT * FROM indexing_jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        raise KeyError("Indexing job not found")
    item = dict(row)
    total = item["total"] or 0
    processed = item["processed"] or 0
    item["percent"] = round(processed * 100 / total, 1) if total else 100
    return item

from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from backend.db import initialize, db
from backend.ingestion import scan_folder, start_folder_index_job, get_index_job
from backend.organization import (
    preview, start_preview_job, get_preview_job, update_plan, execute_plan, undo_operation,
)
from backend.rag import ask, index_documents, search


initialize()
app = FastAPI(title="Local Document Intelligence Platform", version="1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class FolderRequest(BaseModel):
    source: str
    destination: str | None = None
    instruction: str = "Organize documents by category and year. Put uncertain documents in Review."


class RAGRequest(BaseModel):
    query: str
    limit: int = 8
    source_folder: str | None = None


class ExecuteRequest(BaseModel):
    approved_item_ids: list[str] | None = None
    dry_run: bool = False


class EditPlanRequest(BaseModel):
    instruction: str


@app.get("/api/dashboard")
def dashboard():
    with db() as con:
        counts = {
            "documents": con.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
            "chunks": con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0],
            "pending_review": con.execute(
                "SELECT COUNT(*) FROM documents WHERE category_confidence IS NULL OR category_confidence < 0.65"
            ).fetchone()[0],
            "operations": con.execute("SELECT COUNT(*) FROM organization_operations").fetchone()[0],
        }
        queries = [dict(row) for row in con.execute(
            "SELECT id,query,status,duration_ms,model,created_at FROM rag_traces ORDER BY created_at DESC LIMIT 10"
        )]
    return {"counts": counts, "recent_queries": queries}


@app.post("/api/scan")
def api_scan(request: FolderRequest):
    try:
        return scan_folder(request.source)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/organization/preview")
def api_preview(request: FolderRequest):
    if not request.destination:
        raise HTTPException(400, "Destination folder is required")
    try:
        return preview(request.source, request.destination, request.instruction)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/organization/preview-jobs")
def api_start_organization_preview(request: FolderRequest):
    if not request.destination:
        raise HTTPException(400, "Destination folder is required")
    try:
        return start_preview_job(request.source, request.destination, request.instruction)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/organization/preview-jobs/{job_id}")
def api_organization_preview_status(job_id: str):
    try:
        return get_preview_job(job_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/api/organization/plans/{plan_id}/update")
def api_update_plan(plan_id: str, request: EditPlanRequest):
    try:
        return update_plan(plan_id, request.instruction)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/api/organization/plans/{plan_id}/execute")
def api_execute(plan_id: str, request: ExecuteRequest):
    try:
        return execute_plan(plan_id, request.approved_item_ids, request.dry_run)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/organization/operations/{operation_id}/undo")
def api_undo(operation_id: str):
    return undo_operation(operation_id)


@app.post("/api/rag/index")
def api_index():
    return index_documents()


@app.post("/api/rag/index-folder")
def api_index_folder(request: FolderRequest):
    try:
        return start_folder_index_job(request.source)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/rag/index-jobs/{job_id}")
def api_index_job(job_id: str):
    try:
        return get_index_job(job_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/api/rag/search")
def api_search(request: RAGRequest):
    result = search(request.query, request.limit, request.source_folder)
    return result


@app.post("/api/rag/ask")
def api_ask(request: RAGRequest):
    return ask(request.query, request.limit, request.source_folder)


@app.get("/api/documents")
def documents(category: str | None = None, search: str | None = None, limit: int = Query(100, le=500)):
    with db() as con:
        conditions = []
        params = []
        if category:
            conditions.append("category=?")
            params.append(category)
        if search and search.strip():
            like = f"%{search.strip()}%"
            conditions.append("(filename LIKE ? OR source_path LIKE ? OR category LIKE ?)")
            params.extend([like, like, like])
        where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        rows = con.execute(
            "SELECT id,filename,file_type,source_path,category,category_confidence,"
            "sha256,size,status,error,created_at AS added_at FROM documents"
            + where + " ORDER BY created_at DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
    return [dict(row) for row in rows]


@app.get("/api/rag/traces")
def rag_traces(limit: int = Query(50, le=200)):
    with db() as con:
        rows = con.execute(
            "SELECT * FROM rag_traces ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(row) for row in rows]


@app.get("/api/organization/history")
def organization_history():
    with db() as con:
        operations = [dict(row) for row in con.execute(
            "SELECT * FROM organization_operations ORDER BY started_at DESC"
        )]
        plans = [dict(row) for row in con.execute(
            "SELECT * FROM organization_plans ORDER BY created_at DESC"
        )]
    return {"operations": operations, "plans": plans}

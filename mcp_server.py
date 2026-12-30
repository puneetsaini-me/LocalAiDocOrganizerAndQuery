import json
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from backend.db import initialize, db
from backend.ingestion import scan_folder
from backend.organization import preview, update_plan, execute_plan, undo_operation
from backend.rag import ask, index_documents, search


initialize()
mcp = FastMCP("Local Document Intelligence")


@mcp.tool()
def scan_drive(source: str) -> dict:
    """Recursively scan and index a local source folder."""
    return scan_folder(source)


@mcp.tool()
def classify_documents(source: str) -> dict:
    """Scan and classify documents, returning a read-only classification summary."""
    result = scan_folder(source)
    with db() as con:
        rows = [dict(row) for row in con.execute(
            "SELECT id,filename,category,category_confidence,status,error FROM documents "
            "WHERE source_path LIKE ?", (str(Path(source).resolve()) + "%",)
        )]
    return {"scan": result, "documents": rows}


@mcp.tool()
def search_documents(query: str, limit: int = 8) -> dict:
    """Search document chunks using keyword/FTS retrieval."""
    return search(query, limit)


@mcp.tool()
def index_folder(folder: str) -> dict:
    """Scan a folder and index its supported documents for RAG."""
    result = scan_folder(folder)
    source = str(Path(folder).expanduser().resolve())
    with db() as con:
        rows = con.execute(
            "SELECT id FROM documents WHERE source_path LIKE ? AND status='processed'",
            (source + "%",),
        ).fetchall()
    document_ids = [row["id"] for row in rows]
    from backend.rag import index_documents
    indexed = index_documents(document_ids)
    return {
        "source": source,
        "scan": result,
        "indexed_documents": len(document_ids),
        "indexed_chunks": indexed["indexed_chunks"],
    }


@mcp.tool()
def ask_knowledge_base(query: str, limit: int = 8) -> dict:
    """Ask the local RAG knowledge base a question and receive citations."""
    return ask(query, limit)


@mcp.tool()
def get_document(document_id: str) -> dict:
    """Get document metadata by stable document ID."""
    with db() as con:
        row = con.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
    return dict(row) if row else {"error": "Document not found"}


@mcp.tool()
def get_document_content(document_id: str) -> dict:
    """Get extracted document text and pages."""
    with db() as con:
        doc = con.execute("SELECT id,filename,extracted_text FROM documents WHERE id=?", (document_id,)).fetchone()
        pages = [dict(row) for row in con.execute(
            "SELECT page_number,text FROM document_pages WHERE document_id=? ORDER BY page_number",
            (document_id,),
        )]
    return {"document": dict(doc) if doc else None, "pages": pages}


@mcp.tool()
def list_documents(limit: int = 100) -> list:
    """List indexed documents."""
    with db() as con:
        rows = con.execute(
            "SELECT id,filename,file_type,source_path,category,status FROM documents LIMIT ?", (limit,)
        ).fetchall()
    return [dict(row) for row in rows]


@mcp.tool()
def get_document_chunks(document_id: str) -> list:
    """List generated chunks for a document."""
    with db() as con:
        rows = con.execute(
            "SELECT id,text,page_number,chunk_index,token_count FROM chunks WHERE document_id=?",
            (document_id,),
        ).fetchall()
    return [dict(row) for row in rows]


@mcp.tool()
def get_rag_stats() -> dict:
    """Get document, chunk, and trace counts."""
    with db() as con:
        return {
            "documents": con.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
            "chunks": con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0],
            "traces": con.execute("SELECT COUNT(*) FROM rag_traces").fetchone()[0],
        }


@mcp.tool()
def preview_organization(source: str, destination: str, instruction: str) -> dict:
    """Create a read-only organization preview. This never copies files."""
    return preview(source, destination, instruction)


@mcp.tool()
def update_organization_plan(plan_id: str, instruction: str) -> dict:
    """Update an existing organization plan using natural language."""
    return update_plan(plan_id, instruction)


@mcp.tool()
def organize_documents(plan_id: str, explicit_approval: bool) -> dict:
    """Copy approved plan files only. explicit_approval must be true."""
    if explicit_approval is not True:
        return {"error": "Explicit approval is required"}
    return execute_plan(plan_id)


@mcp.tool()
def find_duplicate_documents() -> list:
    """Find duplicate files by SHA-256 hash."""
    with db() as con:
        rows = con.execute(
            "SELECT sha256,COUNT(*) AS count,GROUP_CONCAT(source_path,'|') AS paths "
            "FROM documents GROUP BY sha256 HAVING count>1"
        ).fetchall()
    return [dict(row) for row in rows]


@mcp.tool()
def get_organization_history() -> dict:
    """Get organization operation history."""
    with db() as con:
        return {
            "operations": [dict(r) for r in con.execute(
                "SELECT * FROM organization_operations ORDER BY started_at DESC"
            )],
            "files": [dict(r) for r in con.execute(
                "SELECT * FROM organization_operation_files ORDER BY id DESC"
            )],
        }


@mcp.tool()
def undo_organization(operation_id: str) -> dict:
    """Remove files created by an organization operation after hash verification."""
    return undo_operation(operation_id)


if __name__ == "__main__":
    mcp.run(transport="stdio")

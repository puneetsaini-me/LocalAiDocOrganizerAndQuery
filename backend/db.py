import sqlite3
from contextlib import contextmanager
from backend.config import DB_PATH


def connect():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute(
        "CREATE TABLE IF NOT EXISTS indexing_jobs ("
        "id TEXT PRIMARY KEY, source TEXT, status TEXT, total INTEGER,"
        "processed INTEGER, error TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,"
        "updated_at TEXT DEFAULT CURRENT_TIMESTAMP)"
    )
    columns = {row["name"] for row in con.execute("PRAGMA table_info(indexing_jobs)").fetchall()}
    if "indexed_chunks" not in columns:
        con.execute("ALTER TABLE indexing_jobs ADD COLUMN indexed_chunks INTEGER DEFAULT 0")
    if "current_file" not in columns:
        con.execute("ALTER TABLE indexing_jobs ADD COLUMN current_file TEXT")
    con.commit()
    return con


@contextmanager
def db():
    con = connect()
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def initialize():
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS documents (
            id TEXT PRIMARY KEY, source_path TEXT UNIQUE NOT NULL, filename TEXT NOT NULL,
            file_type TEXT, sha256 TEXT NOT NULL, size INTEGER, modified_at TEXT,
            extracted_text TEXT, category TEXT, category_confidence REAL,
            classification_reason TEXT,
            metadata_json TEXT, status TEXT DEFAULT 'processed', error TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS document_pages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, document_id TEXT NOT NULL,
            page_number INTEGER, text TEXT,
            FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS chunks (
            id TEXT PRIMARY KEY, document_id TEXT NOT NULL, text TEXT NOT NULL,
            page_number INTEGER, chunk_index INTEGER, token_count INTEGER,
            model_version TEXT, embedding_json TEXT,
            FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS document_metadata (
            document_id TEXT NOT NULL, field TEXT NOT NULL, value TEXT,
            confidence REAL, evidence TEXT,
            PRIMARY KEY(document_id, field),
            FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS indexing_jobs (
            id TEXT PRIMARY KEY, source TEXT, status TEXT, total INTEGER,
            processed INTEGER, error TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS organization_jobs (
            id TEXT PRIMARY KEY, source TEXT NOT NULL, destination TEXT NOT NULL,
            instruction TEXT NOT NULL, status TEXT NOT NULL, total INTEGER NOT NULL,
            processed INTEGER NOT NULL DEFAULT 0, current_file TEXT, plan_id TEXT,
            error TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS organization_rules (
            id TEXT PRIMARY KEY, name TEXT, instruction TEXT, destination TEXT,
            rules_json TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS organization_plans (
            id TEXT PRIMARY KEY, source TEXT, destination TEXT, instruction TEXT,
            status TEXT DEFAULT 'preview', created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS organization_plan_items (
            id TEXT PRIMARY KEY, plan_id TEXT NOT NULL,
            source_path TEXT NOT NULL, filename TEXT, category TEXT,
            extracted_year TEXT, destination_folder TEXT, destination_filename TEXT,
            confidence REAL, reason TEXT, date_evidence TEXT, date_confidence REAL,
            warnings TEXT, status TEXT DEFAULT 'pending',
            FOREIGN KEY(plan_id) REFERENCES organization_plans(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS organization_operations (
            id TEXT PRIMARY KEY, plan_id TEXT, status TEXT, dry_run INTEGER DEFAULT 0,
            total INTEGER, successful INTEGER, failed INTEGER,
            started_at TEXT DEFAULT CURRENT_TIMESTAMP, completed_at TEXT
        );
        CREATE TABLE IF NOT EXISTS organization_operation_files (
            id TEXT PRIMARY KEY, operation_id TEXT NOT NULL, plan_item_id TEXT,
            source_path TEXT, destination_path TEXT, source_sha256 TEXT,
            destination_sha256 TEXT, status TEXT, error TEXT,
            FOREIGN KEY(operation_id) REFERENCES organization_operations(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS rag_traces (
            id TEXT PRIMARY KEY, query TEXT, answer TEXT, model TEXT,
            status TEXT, duration_ms INTEGER, prompt TEXT, context TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS rag_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, trace_id TEXT, event TEXT,
            timing_ms INTEGER, payload TEXT
        );
        CREATE TABLE IF NOT EXISTS retrieval_results (
            trace_id TEXT, chunk_id TEXT, score REAL, rank INTEGER, method TEXT,
            PRIMARY KEY(trace_id, chunk_id)
        );
        CREATE TABLE IF NOT EXISTS evaluation_runs (
            id TEXT PRIMARY KEY, name TEXT, status TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS evaluation_results (
            id TEXT PRIMARY KEY, run_id TEXT, question TEXT,
            context_precision REAL, context_recall REAL, faithfulness REAL,
            answer_relevancy REAL, recall_at_k REAL, mrr REAL
        );
        """)
        con.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
            chunk_id UNINDEXED, document_id UNINDEXED, text, filename UNINDEXED
        )
        """)
        columns = {row["name"] for row in con.execute("PRAGMA table_info(indexing_jobs)").fetchall()}
        if "indexed_chunks" not in columns:
            con.execute("ALTER TABLE indexing_jobs ADD COLUMN indexed_chunks INTEGER DEFAULT 0")
        if "current_file" not in columns:
            con.execute("ALTER TABLE indexing_jobs ADD COLUMN current_file TEXT")
        document_columns = {
            row["name"] for row in con.execute("PRAGMA table_info(documents)").fetchall()
        }
        if "classification_reason" not in document_columns:
            con.execute("ALTER TABLE documents ADD COLUMN classification_reason TEXT")
        plan_columns = {
            row["name"] for row in con.execute("PRAGMA table_info(organization_plan_items)").fetchall()
        }
        if "date_evidence" not in plan_columns:
            con.execute("ALTER TABLE organization_plan_items ADD COLUMN date_evidence TEXT")
        if "date_confidence" not in plan_columns:
            con.execute("ALTER TABLE organization_plan_items ADD COLUMN date_confidence REAL")

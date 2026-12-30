# Local Document Intelligence Platform

An offline-first FastAPI, SQLite, FAISS/FTS5, Ollama, and React application for local document RAG and copy-only document organization.

## Features

- Recursive PDF, DOCX, XLSX, PPTX, TXT, Markdown, HTML, CSV, and image discovery
- Rule-based document classification and date/year extraction
- Natural-language organization preview and editable copy-only execution
- SHA-256 verification and verified-hash undo
- Local Ollama answer generation with source citations
- SQLite FTS5 retrieval, chunk and trace inspection
- Independent official-Python-SDK MCP stdio server

## Prerequisites

- Windows 10/11
- Python 3.11 or 3.12 (3.14 is usable for development but is not the recommended runtime)
- Node.js 20+
- Ollama
- Tesseract OCR (optional)

## Install

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
cd frontend
npm install
cd ..
```

## Install local models

```powershell
ollama pull qwen3:4b-instruct-2507-q4_K_M
```

If you pull a different model, set it in the backend process:

```powershell
$env:OLLAMA_MODEL = "qwen3:4b-instruct-2507-q4_K_M"
.\start_backend.ps1
```

The current retrieval implementation uses SQLite FTS5 and lexical fallback. FAISS storage and the embedding model are present as future/configurable infrastructure but are not yet used for semantic embedding retrieval.

## Test RAG end to end

Create a small source folder containing a text file:

```powershell
$testFolder = Join-Path $env:TEMP "local-doc-rag-test"
New-Item -ItemType Directory -Force $testFolder | Out-Null
Set-Content -Path (Join-Path $testFolder "leave-policy.txt") -Value "The annual leave policy allows 20 paid leave days per year. Emergency leave is approved by the team manager."
```

Start Ollama and the backend:

```powershell
ollama serve
.\start_backend.ps1
```

In another PowerShell window, scan and index it:

```powershell
$body = @{ source = "$env:TEMP\local-doc-rag-test" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/scan" -ContentType "application/json" -Body $body
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/rag/index" -ContentType "application/json" -Body "{}"
```

Ask a question:

```powershell
$body = @{ query = "How many paid leave days are allowed?"; limit = 8 } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/rag/ask" -ContentType "application/json" -Body $body
```

The response contains `answer`, `citations`, `retrieved_chunks`, and `timings`. In the UI:

1. Start `.\start_frontend.ps1`.
2. Open `http://127.0.0.1:5173`.
3. Open **Document RAG**.
4. Click **Index documents**.
5. Ask `How many paid leave days are allowed?`.
6. Open **RAG Inspector** to view traces.

## Choose a folder in the RAG UI

Open **Document RAG**, enter a local folder path in **Folder containing documents**, then click **Scan & Index Folder**. The backend scans the folder recursively, extracts supported documents, creates chunks, and updates the FTS5 index. Leave the folder field blank to index every processed document already in the library.

## Organize files and search the library

Open **Document Organizer**, provide source and destination folders, and describe the desired categories/year grouping in the natural-language instructions. Click **Build Organization Plan** to scan the source; the progress bar reports completed files out of the total and the file currently being processed. Review the proposed destination for each file, then click **Proceed — Copy Files** to approve. Files are copied only after approval; originals remain unchanged.

In **Document Library**, search by filename, folder path, or category. The **Added to library** column shows when the document was first indexed.

Organizer classification is intentionally conservative: document identity signals (such as CV structure, explicit receipt/invoice labels, or tax form identifiers) take precedence over incidental keywords in body text. The preview includes the category evidence and date-field evidence used. Year grouping uses category-relevant labeled dates or an explicit typed filename date/period; it does not fall back to the first year mentioned in arbitrary content. Documents without enough category/date evidence remain general or go to Review according to the instruction.

## Run

From two terminals:

```powershell
.\start_backend.ps1
.\start_frontend.ps1
```

Open `http://127.0.0.1:5173`.

## MCP

Run:

```powershell
.\start_mcp.ps1
```

Cursor configuration:

```json
{
  "mcpServers": {
    "local-document-intelligence": {
      "command": "python",
      "args": ["C:/absolute/path/to/mcp_server.py"]
    }
  }
}
```

Continue users can add the same `stdio` command under their MCP server configuration.

Organization execution through MCP requires `explicit_approval=true`. `preview_organization` and `update_organization_plan` are read-only with respect to filesystem files.

## Safety

The organizer only copies files. It never moves or deletes originals, never overwrites destinations, creates unique filenames on collisions, verifies copied hashes, and records every operation. Undo removes only a successfully recorded destination file when its current SHA-256 matches the recorded copy hash.

## Tests

```powershell
python -m pytest -q
```

## API

- `POST /api/scan`
- `POST /api/organization/preview`
- `POST /api/organization/plans/{plan_id}/execute`
- `POST /api/rag/index`
- `POST /api/rag/search`
- `POST /api/rag/ask`
- `GET /api/documents`
- `GET /api/rag/traces`
- `GET /api/organization/history`

Data is stored in `data/app.db` and indexes under `data/`.

import hashlib
import shutil
import threading
import uuid
from pathlib import Path

from backend.db import db
from backend.ingestion import scan_folder
from backend.intelligence import classify, extract_year_evidence, parse_instruction


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def unique_destination(destination: Path) -> Path:
    if not destination.exists():
        return destination
    stem, suffix = destination.stem, destination.suffix
    index = 1
    while True:
        candidate = destination.with_name(f"{stem} ({index}){suffix}")
        if not candidate.exists():
            return candidate
        index += 1


def _validate_folders(source: str, destination: str) -> tuple[Path, Path]:
    source_root = Path(source).expanduser().resolve()
    destination_root = Path(destination).expanduser().resolve()
    if not source_root.exists() or not source_root.is_dir():
        raise ValueError("Source folder does not exist")
    if source_root == destination_root or source_root in destination_root.parents:
        raise ValueError("Destination must not be inside the source folder")
    return source_root, destination_root


def _create_preview(source_root: Path, destination_root: Path, instruction: str, scan: dict) -> dict:
    rules = parse_instruction(instruction)
    plan_id = str(uuid.uuid4())
    items = []
    with db() as con:
        con.execute("INSERT INTO organization_plans(id,source,destination,instruction,status) VALUES(?,?,?,?,?)",
                    (plan_id, str(source_root), str(destination_root), instruction, "preview"))
        rows = con.execute(
            "SELECT id,source_path,filename,extracted_text,status,error FROM documents"
        ).fetchall()
        for row in rows:
            try:
                Path(row["source_path"]).resolve().relative_to(source_root)
            except ValueError:
                continue
            if row["status"] == "error":
                category, confidence = "Unknown / Needs Review", 0.0
                reason = f"Document extraction failed: {row['error'] or 'No parser details reported'}"
                year, date_confidence, date_evidence = None, 0.0, None
            else:
                category, confidence, reason = classify(
                    row["extracted_text"] or "", row["filename"]
                )
                year, date_confidence, date_evidence = extract_year_evidence(
                    row["extracted_text"] or "", category, row["filename"]
                )
            category_folder = category.replace(" / ", "/").replace(" ", "")
            instruction_key = {
                "Payment Receipt": "receipt", "Flight Ticket": "flight",
                "Invoice": "invoice", "Hotel Booking": "hotel",
            }.get(category)
            if category == "Payment Receipt":
                category_folder = "Receipt"
            elif category == "Flight Ticket":
                category_folder = "Flight"
            elif category == "Hotel Booking":
                category_folder = "Hotel"
            elif category == "Invoice":
                category_folder = "Invoice"
            elif category == "Resume / CV":
                category_folder = "Resumes"
            elif category == "Technical Documentation":
                category_folder = "TechnicalDocumentation"
            elif category == "Investment Statement":
                category_folder = "InvestmentStatements"
            if instruction_key and instruction_key in rules["folder_names"]:
                category_folder = rules["folder_names"][instruction_key]
            if year:
                yearly = {
                    "Payment Receipt": rules["receipt_yearly"],
                    "Flight Ticket": rules["flight_yearly"],
                    "Hotel Booking": rules["hotel_yearly"],
                    "Invoice": rules["invoice_yearly"],
                }.get(category, False)
                destination_folder = str(
                    destination_root / category_folder / f"{category_folder}{year}"
                    if yearly else destination_root / category_folder
                )
            elif rules["review_missing"]:
                destination_folder = str(destination_root / "Review" / "UnknownDate")
            else:
                destination_folder = str(destination_root / category_folder)
            warnings = []
            if not year:
                warnings.append("No category-relevant date field found")
            if confidence < 0.7:
                warnings.append("Low classification confidence")
            item_id = str(uuid.uuid4())
            item = {
                "id": item_id, "source_path": row["source_path"], "filename": row["filename"],
                "category": category, "year": year, "destination_folder": destination_folder,
                "destination_filename": row["filename"], "confidence": confidence,
                "reason": reason, "date_evidence": date_evidence,
                "date_confidence": date_confidence, "warnings": warnings,
            }
            items.append(item)
            con.execute("""
            INSERT INTO organization_plan_items(id,plan_id,source_path,filename,category,
                extracted_year,destination_folder,destination_filename,confidence,reason,
                date_evidence,date_confidence,warnings,status)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (item_id, plan_id, row["source_path"], row["filename"], category, year,
                  destination_folder, row["filename"], confidence, reason, date_evidence,
                  date_confidence, "|".join(warnings), "pending"))
    return {"plan_id": plan_id, "source": str(source_root), "destination": str(destination_root),
            "instruction": instruction, "scan": scan, "rules": rules, "items": items}


def preview(source: str, destination: str, instruction: str) -> dict:
    source_root, destination_root = _validate_folders(source, destination)
    scan = scan_folder(str(source_root))
    return _create_preview(source_root, destination_root, instruction, scan)


def start_preview_job(source: str, destination: str, instruction: str) -> dict:
    source_root, destination_root = _validate_folders(source, destination)
    files = [
        path for path in source_root.rglob("*")
        if path.is_file() and path.suffix.lower() in {
            ".pdf", ".docx", ".xlsx", ".pptx", ".txt", ".md", ".html",
            ".htm", ".csv", ".jpg", ".jpeg", ".png", ".bmp", ".tiff",
        }
    ]
    job_id = str(uuid.uuid4())
    with db() as con:
        con.execute(
            "INSERT INTO organization_jobs"
            "(id,source,destination,instruction,status,total) VALUES(?,?,?,?,?,?)",
            (job_id, str(source_root), str(destination_root), instruction, "scanning", len(files)),
        )

    def run():
        def progress(processed, total, current_file, errors):
            with db() as con:
                con.execute(
                    "UPDATE organization_jobs SET processed=?,total=?,current_file=?,"
                    "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (processed, total, current_file, job_id),
                )
        try:
            scan = scan_folder(str(source_root), progress_callback=progress)
            with db() as con:
                con.execute(
                    "UPDATE organization_jobs SET status='planning',current_file=NULL,"
                    "updated_at=CURRENT_TIMESTAMP WHERE id=?", (job_id,),
                )
            result = _create_preview(source_root, destination_root, instruction, scan)
            with db() as con:
                con.execute(
                    "UPDATE organization_jobs SET status='plan_ready',plan_id=?,"
                    "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (result["plan_id"], job_id),
                )
        except Exception as exc:
            with db() as con:
                con.execute(
                    "UPDATE organization_jobs SET status='failed',error=?,current_file=NULL,"
                    "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (str(exc), job_id),
                )

    threading.Thread(target=run, daemon=True, name=f"organize-preview-{job_id}").start()
    return {"job_id": job_id, "source": str(source_root), "total": len(files), "status": "scanning"}


def get_preview_job(job_id: str) -> dict:
    with db() as con:
        row = con.execute("SELECT * FROM organization_jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise KeyError("Organization preview job not found")
        result = dict(row)
        if result["plan_id"]:
            plan = con.execute(
                "SELECT id,source,destination,instruction,status FROM organization_plans WHERE id=?",
                (result["plan_id"],),
            ).fetchone()
            items = con.execute(
                "SELECT * FROM organization_plan_items WHERE plan_id=? ORDER BY filename",
                (result["plan_id"],),
            ).fetchall()
            result["plan"] = {
                **dict(plan),
                "items": [
                    {**dict(item), "warnings": item["warnings"].split("|") if item["warnings"] else []}
                    for item in items
                ],
            }
    total = result["total"] or 0
    result["percent"] = round((result["processed"] or 0) * 100 / total, 1) if total else 100
    return result


def update_plan(plan_id: str, instruction: str) -> dict:
    preview_plan = None
    with db() as con:
        plan = con.execute("SELECT * FROM organization_plans WHERE id=?", (plan_id,)).fetchone()
        if not plan:
            raise ValueError("Organization plan not found")
        rules = parse_instruction(instruction)
        con.execute("UPDATE organization_plans SET instruction=? WHERE id=?", (instruction, plan_id))
        rows = con.execute("SELECT * FROM organization_plan_items WHERE plan_id=?", (plan_id,)).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            destination_folder = Path(row["destination_folder"])
            if rules["review_missing"] and not row["extracted_year"]:
                destination_folder = Path(plan["destination"]) / "Review" / "UnknownDate"
                con.execute("UPDATE organization_plan_items SET destination_folder=? WHERE id=?",
                            (str(destination_folder), row["id"]))
            item["destination_folder"] = str(destination_folder)
            items.append(item)
        preview_plan = {"plan_id": plan_id, "instruction": instruction, "rules": rules, "items": items}
    return preview_plan


def execute_plan(plan_id: str, approved_item_ids: list[str] | None = None, dry_run: bool = False) -> dict:
    operation_id = str(uuid.uuid4())
    with db() as con:
        plan = con.execute("SELECT * FROM organization_plans WHERE id=?", (plan_id,)).fetchone()
        if not plan:
            raise ValueError("Organization plan not found")
        if plan["status"] != "preview":
            raise ValueError("Organization plan has already been processed")
        query = "SELECT * FROM organization_plan_items WHERE plan_id=?"
        params = [plan_id]
        if approved_item_ids:
            placeholders = ",".join("?" for _ in approved_item_ids)
            query += f" AND id IN ({placeholders})"
            params.extend(approved_item_ids)
        items = con.execute(query, params).fetchall()
        con.execute("""
        INSERT INTO organization_operations(id,plan_id,status,dry_run,total,successful,failed)
        VALUES(?,?,?,?,?,?,0)
        """, (operation_id, plan_id, "running", int(dry_run), len(items), 0))

    successful = 0
    failed = 0
    for row in items:
        source = Path(row["source_path"])
        destination_dir = Path(row["destination_folder"])
        destination = unique_destination(destination_dir / row["destination_filename"])
        source_hash = sha256_file(source) if source.exists() else ""
        status = "success"
        error = None
        destination_hash = None
        try:
            if not source.exists():
                raise FileNotFoundError("Original source file no longer exists")
            if not dry_run:
                destination_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
                destination_hash = sha256_file(destination)
                if source_hash != destination_hash:
                    raise RuntimeError("Copied file hash differs from source hash")
        except Exception as exc:
            status = "failed"
            error = str(exc)
            failed += 1
        else:
            successful += 1
        file_id = str(uuid.uuid4())
        with db() as con:
            con.execute("""
            INSERT INTO organization_operation_files
            (id,operation_id,plan_item_id,source_path,destination_path,source_sha256,
             destination_sha256,status,error)
            VALUES(?,?,?,?,?,?,?,?,?)
            """, (file_id, operation_id, row["id"], str(source), str(destination), source_hash,
                  destination_hash, status, error))
    final_status = "dry_run" if dry_run else ("completed" if failed == 0 else "completed_with_errors")
    with db() as con:
        con.execute("""
        UPDATE organization_operations SET status=?,successful=?,failed=?,completed_at=CURRENT_TIMESTAMP
        WHERE id=?
        """, (final_status, successful, failed, operation_id))
        con.execute("UPDATE organization_plans SET status=? WHERE id=?",
                    ("executed" if not dry_run else "dry_run", plan_id))
    return {"operation_id": operation_id, "status": final_status, "total": len(items),
            "successful": successful, "failed": failed}


def undo_operation(operation_id: str) -> dict:
    removed = 0
    failed = 0
    with db() as con:
        rows = con.execute("""
        SELECT * FROM organization_operation_files WHERE operation_id=? AND status='success'
        """, (operation_id,)).fetchall()
    for row in rows:
        destination = Path(row["destination_path"])
        try:
            if not destination.exists():
                raise FileNotFoundError("Destination no longer exists")
            if sha256_file(destination) != row["destination_sha256"]:
                raise RuntimeError("Destination hash changed; refusing to remove")
            destination.unlink()
            removed += 1
            with db() as con:
                con.execute("UPDATE organization_operation_files SET status='undone' WHERE id=?",
                            (row["id"],))
        except Exception:
            failed += 1
    return {"operation_id": operation_id, "removed": removed, "failed": failed}

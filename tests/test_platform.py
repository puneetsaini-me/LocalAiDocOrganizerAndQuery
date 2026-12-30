from pathlib import Path
import hashlib
import pytest

from backend.intelligence import classify, extract_year, parse_instruction
from backend.organization import unique_destination


@pytest.fixture
def isolated_database(tmp_path, monkeypatch):
    import backend.db as database
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "test-platform.db")
    from backend.db import initialize
    initialize()


def test_flight_ticket_classification():
    category, confidence, _ = classify("Flight Ticket PNR ABC123 Passenger Puneet Departure 15 March 2025")
    assert category == "Flight Ticket"
    assert confidence >= 0.6


def test_receipt_invoice_differentiation():
    receipt, _, _ = classify("Payment receipt merchant paid transaction")
    invoice, _, _ = classify("Invoice number INV-42 subtotal due date")
    assert receipt == "Payment Receipt"
    assert invoice == "Invoice"


def test_resume_is_not_classified_from_incidental_transaction_and_invoice_terms():
    text = (
        "EDUCATION\nM. Tech, Graduated June 2014\n"
        "EMPLOYMENT HISTORY\nSoftware Engineer, 2019 to Present\n"
        "Designed a common pool of validators among transaction nodes.\n"
        "Implemented an invoice generation service."
    )
    category, confidence, reason = classify(text, filename="Senior_SoftwareEngineer.pdf")
    assert category == "Resume / CV"
    assert confidence >= 0.8
    assert "employment history" in reason.lower()


def test_technical_in_flight_phrase_is_not_a_flight_ticket():
    text = (
        "Code reference: the in-flight load is shared between cache clients. "
        "Interface contract lists all clone requirements."
    )
    category, _, _ = classify(text, filename="TTL_Fallback_Caching_Code_Reference.pdf")
    assert category != "Flight Ticket"


def test_paid_or_credited_financial_phrase_is_not_a_receipt():
    text = (
        "Equity compensation statement. ESPP and RSU holdings. "
        "Total gross amount paid/credited with respect to holding during period."
    )
    category, _, _ = classify(text, filename="FA_2023_24.xlsx")
    assert category != "Payment Receipt"


def test_year_is_not_guessed_from_resume_or_general_document_text():
    resume_year, _ = extract_year(
        "Graduated June 2014. Employment history: Software Engineer, 2019 to 2024.",
        "Resume / CV",
    )
    exam_year, _ = extract_year(
        "Mock test question: In 1945, an event took place. Copyright 2010.",
        "General Document",
    )
    assert resume_year is None
    assert exam_year is None


def test_labeled_receipt_date_formats_are_parsed_with_high_confidence():
    year, confidence = extract_year(
        "Spreadsheet: Transaction Date | Total amount\n31th Dec 2018 | 100.00",
        "Payment Receipt",
    )
    assert year == "2018"
    assert confidence >= 0.85


def test_typed_filename_dates_and_investment_periods_are_extracted():
    tax_year, tax_confidence = extract_year(
        "", "Tax Document", filename="IRS Form 1042-S 12_31_2024.pdf"
    )
    statement_period, period_confidence = extract_year(
        "ESPP and RSU holdings statement.",
        "Investment Statement",
        filename="FA_2023_24.xlsx",
    )
    assert tax_year == "2024"
    assert tax_confidence >= 0.75
    assert statement_period == "2023-2024"
    assert period_confidence >= 0.9


def test_xlsx_date_cells_are_exported_as_iso_and_labeled_year_is_found(tmp_path):
    from datetime import datetime
    from openpyxl import Workbook
    from backend.ingestion import extract

    path = tmp_path / "receipt-data.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Transaction Date", "Total amount"])
    sheet.append([datetime(2018, 12, 31), 100])
    workbook.save(path)

    text, _, _ = extract(path)
    year, confidence = extract_year(text, "Payment Receipt")
    assert "2018-12-31" in text
    assert year == "2018"
    assert confidence >= 0.85


def test_organization_instruction_selects_named_folder_and_year_grouping():
    rules = parse_instruction(
        "Put all payment receipts in the Receipts folder. "
        "Separate receipts by transaction year. Keep invoices separate."
    )
    assert rules["folder_names"]["receipt"] == "Receipts"
    assert rules["receipt_yearly"] is True
    assert rules["invoice_yearly"] is False


def test_year_and_unknown_date():
    year, confidence = extract_year("Travel date: 15 March 2025", "Flight Ticket")
    assert year == "2025"
    assert confidence > 0
    year, confidence = extract_year("No date is present", "General Document")
    assert year is None
    assert confidence == 0


def test_unique_destination_collision(tmp_path):
    first = tmp_path / "ticket.pdf"
    first.write_text("existing")
    result = unique_destination(first)
    assert result.name == "ticket (1).pdf"
    assert not result.exists()


def test_copy_hash_verification(tmp_path):
    source = tmp_path / "source.txt"
    destination = tmp_path / "destination.txt"
    source.write_bytes(b"original")
    destination.write_bytes(source.read_bytes())
    assert hashlib.sha256(source.read_bytes()).hexdigest() == hashlib.sha256(destination.read_bytes()).hexdigest()


def test_original_remains_unchanged_after_organization(tmp_path, isolated_database):
    from backend.organization import preview, execute_plan

    source = tmp_path / "source"
    destination = tmp_path / "organized"
    source.mkdir()
    original = source / "receipt.pdf"
    original.write_bytes(b"%PDF-1.4\nPayment receipt merchant paid 15 March 2025")
    before = hashlib.sha256(original.read_bytes()).hexdigest()
    plan = preview(str(source), str(destination), "Put receipts in a Receipt folder")
    assert plan["items"][0]["category"] == "Unknown / Needs Review"
    assert "PdfStreamError" in plan["items"][0]["reason"]
    execute_plan(plan["plan_id"], dry_run=True)
    assert original.exists()
    assert hashlib.sha256(original.read_bytes()).hexdigest() == before


def test_folder_index_only_includes_folder_documents(tmp_path, isolated_database):
    from backend.db import db
    from backend.ingestion import scan_folder
    from backend.rag import index_documents

    source = tmp_path / "rag-source"
    source.mkdir()
    (source / "policy.txt").write_text("The leave policy allows 20 paid leave days.")

    scan_result = scan_folder(str(source))
    source_prefix = str(source.resolve())
    with db() as con:
        rows = con.execute(
            "SELECT id FROM documents WHERE source_path LIKE ? AND status='processed'",
            (source_prefix + "%",),
        ).fetchall()
    ids = [row["id"] for row in rows]
    result = index_documents(ids)

    assert scan_result["processed"] >= 1
    assert len(ids) >= 1
    assert result["indexed_chunks"] >= 1


def test_background_folder_index_job_reports_progress(tmp_path, isolated_database):
    import time
    from backend.ingestion import start_folder_index_job, get_index_job

    source = tmp_path / "job-source"
    source.mkdir()
    (source / "policy.txt").write_text("The leave policy allows 20 paid leave days.")

    started = start_folder_index_job(str(source))
    final = get_index_job(started["job_id"])
    deadline = time.time() + 10
    while final["status"] == "running" and time.time() < deadline:
        time.sleep(0.05)
        final = get_index_job(started["job_id"])

    assert final["total"] == 1
    assert final["status"] == "completed"
    assert final["processed"] == 1
    assert final["percent"] == 100


def test_organizer_progress_plan_then_approved_copy_and_library_search(tmp_path, isolated_database):
    import time
    from backend.db import initialize, db
    from backend.organization import start_preview_job, get_preview_job, execute_plan
    from backend.main import documents

    initialize()
    source = tmp_path / "source-docs"
    destination = tmp_path / "organized-docs"
    source.mkdir()
    original = source / "receipt-2025.txt"
    original.write_text("Payment receipt merchant paid transaction date 15 March 2025.")
    original_hash = hashlib.sha256(original.read_bytes()).hexdigest()
    instruction = (
        "Create Receipts folder for payment receipts. "
        "Separate receipts by transaction year. Put uncertain documents in Review."
    )

    started = start_preview_job(str(source), str(destination), instruction)
    status = get_preview_job(started["job_id"])
    deadline = time.time() + 10
    while status["status"] in {"scanning", "planning"} and time.time() < deadline:
        time.sleep(0.05)
        status = get_preview_job(started["job_id"])

    assert status["status"] == "plan_ready"
    assert status["total"] == 1
    assert status["processed"] == 1
    assert status["percent"] == 100
    assert len(status["plan"]["items"]) == 1
    item = status["plan"]["items"][0]
    assert item["category"] == "Payment Receipt"
    assert item["extracted_year"] == "2025"
    assert "payment receipt" in item["reason"].lower()
    assert "transaction date" in item["date_evidence"].lower()
    assert Path(item["destination_folder"]).parts[-2:] == ("Receipts", "Receipts2025")
    assert not destination.exists()

    result = execute_plan(status["plan_id"])
    copied = destination / "Receipts" / "Receipts2025" / original.name
    assert result["status"] == "completed"
    assert copied.exists()
    assert hashlib.sha256(copied.read_bytes()).hexdigest() == original_hash
    assert original.exists()
    assert hashlib.sha256(original.read_bytes()).hexdigest() == original_hash

    with db() as con:
        added = con.execute(
            "SELECT created_at FROM documents WHERE source_path=?", (str(original.resolve()),)
        ).fetchone()
    assert added["created_at"]
    library_rows = documents(search="receipt-2025", limit=100)
    assert any(row["filename"] == original.name and row["added_at"] == added["created_at"]
               for row in library_rows)
    assert documents(search="not-a-file", limit=100) == []

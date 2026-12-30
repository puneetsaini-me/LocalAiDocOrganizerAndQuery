import re
from pathlib import Path
from typing import Optional


MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
DATE_TOKEN = re.compile(
    rf"\b(?:"
    rf"\d{{4}}[./_-]\d{{1,2}}[./_-]\d{{1,2}}|"
    rf"\d{{1,2}}[./_-]\d{{1,2}}[./_-]\d{{2,4}}|"
    rf"\d{{1,2}}(?:st|nd|rd|th)?\s+{MONTH}\.?\s+\d{{4}}|"
    rf"{MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?[,]?\s+\d{{4}}|"
    rf"{MONTH}\.?\s+\d{{4}}"
    rf")\b",
    re.IGNORECASE,
)

YEAR_FIELDS = {
    "Payment Receipt": (
        r"\b(?:transaction\s+date|date\s+of\s+transaction|payment\s+date|"
        r"date\s+of\s+payment|date\s+paid|paid\s+on|receipt\s+date|purchase\s+date)\b",
    ),
    "Flight Ticket": (
        r"\b(?:departure\s+date|arrival\s+date|travel\s+date|date\s+of\s+travel|journey\s+date)\b",
    ),
    "Hotel Booking": (
        r"\b(?:check[- ]?in(?:\s+date)?|arrival\s+date|stay\s+from)\b",
    ),
    "Invoice": (
        r"\b(?:invoice\s+date|date\s+of\s+issue|issued\s+on|billing\s+date)\b",
    ),
    "Tax Document": (
        r"\b(?:tax\s+year|reporting\s+year|tax\s+period|year\s+ended|"
        r"for\s+the\s+year\s+ended)\b",
    ),
    "Investment Statement": (
        r"\b(?:statement\s+period|period\s+ended|period\s+from|as\s+of\s+date)\b",
    ),
    "Bank Statement": (
        r"\b(?:statement\s+period|period\s+ended|period\s+from|statement\s+date)\b",
    ),
}


def _matches(pattern: str, text: str) -> list[str]:
    return [match.group(0).strip() for match in re.finditer(pattern, text, re.IGNORECASE)]


def classify(text: str, filename: str | None = None) -> tuple[str, float, str]:
    """Classify conservatively; the reason records the signals that justified it."""
    content = text or ""
    lowered = content.lower()
    name = Path(filename).name.lower() if filename else ""

    resume_signals = []
    if re.search(r"\b(?:resume|résumé|curriculum vitae|cv)\b", name):
        resume_signals.append("resume/CV filename")
    if re.search(r"\b(?:resume|curriculum vitae)\b", lowered):
        resume_signals.append("resume/CV heading")
    if re.search(r"\bemployment history\b", lowered):
        resume_signals.append("employment history")
    if re.search(r"\bwork experience\b", lowered):
        resume_signals.append("work experience")
    if re.search(r"\beducation\b", lowered):
        resume_signals.append("education section")
    if (
        "education section" in resume_signals
        and any(signal in resume_signals for signal in ("employment history", "work experience"))
    ):
        return "Resume / CV", 0.97, "Resume structure: " + ", ".join(resume_signals)
    if resume_signals and any("filename" in signal or "heading" in signal for signal in resume_signals):
        return "Resume / CV", 0.97, "Resume identity: " + ", ".join(resume_signals)

    tax_markers = _matches(
        r"\b(?:W[\s-]?8(?:BEN)?|W[\s-]?9|1042-S|1099(?:-[A-Z])?|"
        r"tax return|income tax)\b",
        f"{name}\n{content[:4000]}",
    )
    if tax_markers:
        return "Tax Document", 0.94, "Tax form/heading evidence: " + ", ".join(dict.fromkeys(tax_markers))

    investment_signals = _matches(r"\b(?:ESPP|RSU|dividend|holdings?)\b", content)
    if (
        (len(set(value.lower() for value in investment_signals)) >= 2
         and re.search(r"\b(?:statement|period|gross amount|shares)\b", lowered))
        or (re.search(r"\bESPP\b", content, re.I) and re.search(r"\bRSU\b", content, re.I))
    ):
        return "Investment Statement", 0.92, (
            "Investment statement evidence: " + ", ".join(dict.fromkeys(investment_signals))
        )

    normalized_name = re.sub(r"[_-]+", " ", name)
    technical_name = re.search(
        r"\b(?:code|api|technical|style guide|reference|documentation|design doc)\b",
        normalized_name,
    )
    if technical_name:
        return "Technical Documentation", 0.9, (
            "Technical document filename: " + Path(filename).name
        )

    explicit_categories = [
        (
            "Flight Ticket",
            r"\b(?:flight\s+(?:e-)?ticket|airline\s+ticket|boarding\s+pass|"
            r"electronic\s+ticket|e-ticket)\b",
        ),
        (
            "Payment Receipt",
            r"\b(?:payment\s+receipt|transaction\s+receipt|cash\s+receipt|"
            r"receipt\s+(?:number|no\.?|date)|proof\s+of\s+payment|payment\s+confirmation)\b",
        ),
        (
            "Invoice",
            r"\b(?:invoice\s+(?:number|no\.?|date|total)|bill\s+to)\b",
        ),
        (
            "Hotel Booking",
            r"\b(?:hotel\s+booking|hotel\s+reservation|accommodation\s+booking)\b",
        ),
        (
            "Bank Statement",
            r"\b(?:bank\s+statement|account\s+statement)\b",
        ),
        (
            "Contract",
            r"\b(?:contract\s+agreement|service\s+agreement|lease\s+agreement)\b",
        ),
        (
            "Medical Bill",
            r"\b(?:medical\s+bill|hospital\s+bill|pharmacy\s+receipt)\b",
        ),
    ]
    for category, pattern in explicit_categories:
        matches = _matches(pattern, f"{name}\n{content[:5000]}")
        if matches:
            return category, 0.95, f"Document-specific evidence: {', '.join(dict.fromkeys(matches))}"

    # Category-specific combinations can qualify when no exact document title exists.
    if (
        re.search(r"\bPNR\b", content, re.I)
        and re.search(r"\b(?:airline|flight\s*(?:no|number)|passenger)\b", content, re.I)
    ):
        return "Flight Ticket", 0.9, "Flight evidence: PNR plus passenger/airline details"
    if (
        re.search(r"\bhotel\b", content, re.I)
        and re.search(r"\bcheck[- ]?in\b", content, re.I)
        and re.search(r"\bcheck[- ]?out\b", content, re.I)
    ):
        return "Hotel Booking", 0.9, "Hotel evidence: hotel name with check-in and check-out"
    if (
        re.search(r"\binvoice\b", content[:500], re.I)
        and re.search(r"\b(?:due date|subtotal|total amount)\b", content, re.I)
        and re.search(r"\b(?:vendor|bill to|supplier)\b", content, re.I)
    ):
        return "Invoice", 0.88, "Invoice heading with vendor and amount/date fields"
    if (
        re.search(r"\b(?:payment|transaction)\b", content, re.I)
        and re.search(r"\b(?:merchant|payee)\b", content, re.I)
        and re.search(r"\b(?:amount|currency)\b", content, re.I)
        and re.search(r"\b(?:approved|successful|paid)\b", content, re.I)
    ):
        return "Payment Receipt", 0.86, "Payment evidence: payee, amount, and completed status"
    if (
        re.search(r"\b(?:bank|account)\b", content, re.I)
        and re.search(r"\b(?:opening balance|closing balance|statement period)\b", content, re.I)
    ):
        return "Bank Statement", 0.86, "Account statement with balance/period fields"

    if not lowered.strip() and not name:
        return "Unknown / Needs Review", 0.0, "No filename or extractable text"
    if not lowered.strip():
        return "Unknown / Needs Review", 0.1, "No extractable text"
    if re.search(r"\b(?:receipt|paid|transaction|received|flight|invoice)\b", lowered):
        return "General Document", 0.45, (
            "Only ambiguous category words found; insufficient evidence for a specific type"
        )
    return "General Document", 0.55, "No high-confidence document-category signals found"


def extract_year_evidence(
    text: str,
    category: str,
    filename: str | None = None,
) -> tuple[Optional[str], float, Optional[str]]:
    """Extract a year only from a category-relevant date field or explicit filename date."""
    patterns = YEAR_FIELDS.get(category)
    if not patterns:
        return None, 0.0, None

    content = text or ""
    for label_pattern in patterns:
        for label in re.finditer(label_pattern, content, re.IGNORECASE):
            start = label.end()
            # Tables often put the field name in the header row before its value row.
            value_window = content[start : start + 180]
            date_match = DATE_TOKEN.search(value_window)
            if date_match:
                token = date_match.group(0)
                year_match = re.search(r"(?:19|20)\d{2}", token)
                if year_match:
                    evidence = f"{label.group(0)}: {token}"
                    return year_match.group(0), 0.95, evidence
            year_match = re.search(r"\b(?:19|20)\d{2}\b", value_window)
            if year_match and category == "Tax Document":
                evidence = f"{label.group(0)}: {year_match.group(0)}"
                return year_match.group(0), 0.9, evidence

    # A full date in a specifically typed file name is auditable evidence; a bare year
    # anywhere in the document is not.
    if filename:
        date_match = DATE_TOKEN.search(Path(filename).stem)
        if date_match:
            year_match = re.search(r"(?:19|20)\d{2}", date_match.group(0))
            if year_match:
                evidence = f"Filename date: {date_match.group(0)}"
                return year_match.group(0), 0.78, evidence

    # A year range in an investment-statement name describes the statement period.
    if category == "Investment Statement" and filename:
        match = re.search(r"(?<!\d)(20\d{2})[_-](\d{2})(?!\d)", Path(filename).stem)
        if match:
            start_year = int(match.group(1))
            end_suffix = int(match.group(2))
            end_year = (start_year // 100) * 100 + end_suffix
            if end_year < start_year:
                end_year += 100
            period = f"{start_year}-{end_year}"
            return period, 0.9, f"Statement period in filename: {match.group(0)}"

    return None, 0.0, None


def extract_year(text: str, category: str, filename: str | None = None) -> tuple[Optional[str], float]:
    year, confidence, _ = extract_year_evidence(text, category, filename)
    return year, confidence


def parse_instruction(instruction: str) -> dict:
    text = instruction.lower()
    folder_names = {}
    category_patterns = {
        "receipt": (r"(?:payment\s+)?receipts?", r"(?:receipt|payment receipts?)"),
        "flight": (r"flight tickets?", r"(?:flight|flight tickets?)"),
        "invoice": (r"invoices?", r"invoices?"),
        "hotel": (r"hotel bookings?", r"hotel bookings?"),
    }
    for category, (terms, nouns) in category_patterns.items():
        patterns = [
            rf"(?:create|put|place|save|organize|file)\s+(?:a\s+)?([a-z0-9 _-]+?)\s+folder\s+(?:for|to store|for storing)\s+(?:all\s+)?{terms}",
            rf"{terms}.{{0,50}}?(?:in|into|under)\s+(?:the\s+)?['\"]?([a-z0-9_-]+)['\"]?\s+folder",
            rf"folder\s+(?:called|named)\s+['\"]?([a-z0-9 _-]+?)['\"]?\s+(?:for|to store)\s+(?:all\s+)?{nouns}",
        ]
        match = next((found for pattern in patterns if (found := re.search(pattern, text))), None)
        if match:
            folder_names[category] = re.sub(r"\s+", " ", match.group(1).strip()).title()

    def grouped_by_year(category_terms: str) -> bool:
        return any(
            re.search(category_terms, sentence)
            and re.search(r"\byear\b|\b20\d{2}\b", sentence)
            for sentence in re.split(r"[.;\n]+", text)
        )

    return {
        "instruction": instruction,
        "receipt_yearly": grouped_by_year(r"\b(?:payment\s+)?receipts?\b"),
        "flight_yearly": grouped_by_year(r"\bflight tickets?\b"),
        "hotel_yearly": grouped_by_year(r"\bhotel bookings?\b"),
        "invoice_yearly": grouped_by_year(r"\binvoices?\b"),
        "invoice_separate": "invoice" in text,
        "review_missing": "review" in text or "uncertain" in text,
        "folder_names": folder_names,
    }

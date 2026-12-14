"""Import applicants from a Google Sheet (downloaded as CSV), the way placement cells usually work:
a form was floated, responses landed in a sheet.

Two steps, both stateless (the browser sends the same file twice):
  1. preview: suggest which column is which, then check every row and report problems
     ("120 rows: 4 duplicates, 2 missing an email") before anything is created;
  2. import: create the rows that are ready, through the same ingest path as uploads (queue,
     parsing, duplicate check, scores, eligibility, live board), and report each skipped row.

Resumes: a public Google Drive link in the sheet is downloaded and parsed. Files uploaded through
a Google Form are private, so the recruiter can also upload the form's ZIP of files and each file
is matched to its row by the respondent's name or email.
"""

import csv
import io
import json
import re
import zipfile
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, EmailStr, TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..downloads import ALLOWED_HOSTS
from ..ingest import Applicant, IngestError, find_duplicate, ingest, phone_key
from ..models import Job, User
from ..parsing import file_kind
from ..parsing.extract import ExtractionError
from ..ratelimit import demo_limit
from ..security import require_role

router = APIRouter(prefix="/api/jobs", tags=["import"])

FIELDS = ("name", "email", "phone", "cgpa", "graduation_year", "resume_link", "skills")
# Words that usually appear in each column's header, checked in order.
HEADER_HINTS = {
    "email": ["email", "e-mail", "mail id", "mail"],
    "phone": ["phone", "mobile", "contact no", "contact number", "whatsapp"],
    "cgpa": ["cgpa", "cpi", "gpa", "pointer"],
    "graduation_year": ["graduation", "passing", "passout", "pass out", "batch", "year of"],
    "resume_link": ["resume", "cv", "drive link"],
    "skills": ["skill", "tech stack", "technologies"],
    "name": ["full name", "name of", "candidate", "name"],
}
MAX_ROWS = 1000
MAX_CSV_BYTES = 2 * 1024 * 1024
MAX_ZIP_BYTES = 50 * 1024 * 1024
MAX_ZIP_ENTRIES = 1000
_email = TypeAdapter(EmailStr)


class RowCheck(BaseModel):
    row: int  # spreadsheet row number (header = row 1)
    name: str | None = None
    email: str | None = None
    phone: str | None = None
    cgpa: float | None = None
    graduation_year: int | None = None
    resume_link: str | None = None
    skills: list[str] = []
    status: str = "ready"  # ready | skip | duplicate
    problems: list[str] = []


class ImportPreview(BaseModel):
    headers: list[str]
    mapping: dict[str, str | None]
    total_rows: int
    summary: dict[str, int]
    rows: list[RowCheck]  # every row that has a problem, plus the first rows as a sample


class ImportResult(BaseModel):
    imported: int
    queued: bool
    skipped: list[dict]


def suggest_mapping(headers: list[str]) -> dict[str, str | None]:
    mapping: dict[str, str | None] = {f: None for f in FIELDS}
    used: set[str] = set()
    for field, hints in HEADER_HINTS.items():
        for hint in hints:
            match = next((h for h in headers if h not in used and hint in h.lower()), None)
            if match:
                mapping[field] = match
                used.add(match)
                break
    return mapping


def read_csv(data: bytes) -> tuple[list[str], list[list[str]]]:
    if len(data) > MAX_CSV_BYTES:
        raise HTTPException(status_code=413, detail="The CSV is larger than 2 MB")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    rows = [r for r in csv.reader(io.StringIO(text)) if any(cell.strip() for cell in r)]
    if not rows:
        raise HTTPException(status_code=422, detail="The CSV is empty")
    headers = [h.strip() for h in rows[0]]
    body = rows[1:]
    if len(body) > MAX_ROWS:
        raise HTTPException(status_code=422, detail=f"At most {MAX_ROWS} rows can be imported at once")
    return headers, body


def parse_mapping(raw: str | None, headers: list[str]) -> dict[str, str | None]:
    if not raw:
        return suggest_mapping(headers)
    try:
        given = json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=422, detail="Column mapping isn't valid JSON")
    mapping = {f: (given.get(f) or None) for f in FIELDS}
    unknown = [c for c in mapping.values() if c and c not in headers]
    if unknown:
        raise HTTPException(status_code=422, detail=f"No column called {unknown[0]!r} in the CSV")
    if not mapping["email"]:
        raise HTTPException(status_code=422, detail="Choose which column holds the email address")
    return mapping


def _cell(row: list[str], headers: list[str], column: str | None) -> str:
    if not column:
        return ""
    index = headers.index(column)
    return row[index].strip() if index < len(row) else ""


def _cgpa(value: str, problems: list[str]) -> float | None:
    if not value:
        return None
    if "%" in value:
        problems.append(f"CGPA {value!r} is a percentage; left empty (percentages aren't converted)")
        return None
    match = re.search(r"\d{1,2}(?:\.\d{1,2})?", value)
    scale = re.search(r"/\s*(\d{1,2}(?:\.\d+)?)", value)
    if not match or (scale and float(scale.group(1)) != 10.0) or not 0 < float(match.group()) <= 10:
        problems.append(f"CGPA {value!r} isn't on a 10-point scale; left empty")
        return None
    return float(match.group())


def _year(value: str, problems: list[str]) -> int | None:
    if not value:
        return None
    years = re.findall(r"\b(?:19|20)\d{2}\b", value)
    if not years:
        problems.append(f"Graduation year {value!r} not understood; left empty")
        return None
    return max(int(y) for y in years)


def _is_drive_link(link: str) -> bool:
    return bool(re.match(r"https://([^/]+)/", link)) and re.match(r"https://([^/]+)/", link).group(1) in ALLOWED_HOSTS


def check_rows(db: Session, job: Job, headers: list[str], body: list[list[str]], mapping: dict) -> list[RowCheck]:
    seen_emails: dict[str, int] = {}
    seen_phones: dict[str, int] = {}
    checks: list[RowCheck] = []
    for offset, raw in enumerate(body):
        row = RowCheck(row=offset + 2)
        problems = row.problems
        row.name = _cell(raw, headers, mapping["name"]) or None
        email = _cell(raw, headers, mapping["email"]).lower()
        row.phone = _cell(raw, headers, mapping["phone"]) or None
        row.cgpa = _cgpa(_cell(raw, headers, mapping["cgpa"]), problems)
        row.graduation_year = _year(_cell(raw, headers, mapping["graduation_year"]), problems)
        row.skills = [s.strip() for s in re.split(r"[,;/]", _cell(raw, headers, mapping["skills"])) if s.strip()]
        link = _cell(raw, headers, mapping["resume_link"])
        if link:
            if _is_drive_link(link):
                row.resume_link = link
            else:
                problems.append("Resume link isn't a Google Drive link; imported without it")

        try:
            row.email = str(_email.validate_python(email))
        except ValidationError:
            row.status = "skip"
            problems.append("Missing email" if not email else f"Invalid email {email!r}")
            checks.append(row)
            continue
        if not row.name and not row.resume_link:
            row.status = "skip"
            problems.append("Missing name (and no resume to read it from)")
            checks.append(row)
            continue

        key = phone_key(row.phone)
        if row.email in seen_emails or (key and key in seen_phones):
            first = seen_emails.get(row.email) or seen_phones.get(key)
            row.status = "duplicate"
            problems.append(f"Same person as row {first} in this sheet")
        elif find_duplicate(db, job.id, row.email, row.phone, ""):
            row.status = "duplicate"
            problems.append("Already on this board")
        seen_emails.setdefault(row.email, row.row)
        if key:
            seen_phones.setdefault(key, row.row)
        checks.append(row)
    return checks


def _summary(checks: list[RowCheck]) -> dict[str, int]:
    return {
        "ready": sum(c.status == "ready" for c in checks),
        "duplicates": sum(c.status == "duplicate" for c in checks),
        "skipped": sum(c.status == "skip" for c in checks),
        "with_resume_link": sum(bool(c.resume_link) for c in checks if c.status == "ready"),
        "with_problems": sum(bool(c.problems) for c in checks),
    }


def _job(db: Session, job_id: int) -> Job:
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != "open":
        raise HTTPException(status_code=400, detail="This job is closed")
    return job


@router.post("/{job_id}/import/preview", response_model=ImportPreview)
async def preview_import(
    job_id: int,
    file: UploadFile = File(...),
    mapping: str | None = Form(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_role("admin", "recruiter")),
):
    job = _job(db, job_id)
    headers, body = read_csv(await file.read())
    columns = parse_mapping(mapping, headers) if mapping else suggest_mapping(headers)
    checks = check_rows(db, job, headers, body, columns) if columns["email"] else []
    sample = [c for c in checks if c.problems] + [c for c in checks if not c.problems][:10]
    return ImportPreview(
        headers=headers,
        mapping=columns,
        total_rows=len(body),
        summary=_summary(checks),
        rows=sorted(sample, key=lambda c: c.row),
    )


def _tokens(text: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", text.lower()) if len(t) >= 2}


def read_zip(data: bytes) -> dict[str, bytes]:
    """Resume files from a ZIP, read in memory. Guards against zip bombs (huge when unpacked)."""
    if len(data) > MAX_ZIP_BYTES:
        raise HTTPException(status_code=413, detail="The ZIP is larger than 50 MB")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise HTTPException(status_code=422, detail="That file isn't a valid ZIP")
    entries = [i for i in archive.infolist() if not i.is_dir()]
    if len(entries) > MAX_ZIP_ENTRIES:
        raise HTTPException(status_code=422, detail=f"The ZIP has more than {MAX_ZIP_ENTRIES} files")
    limit = settings.max_upload_mb * 1024 * 1024
    files = {}
    for info in entries:
        name = Path(info.filename).name
        try:
            file_kind("", name)
        except ExtractionError:
            continue  # not a resume file type
        if info.file_size > limit:
            continue
        files[name] = archive.read(info)
    return files


def match_zip_file(row: RowCheck, names: list[str]) -> str | None:
    """Google Form uploads are named like "Resume - Aditi Rao.pdf". Match a row to exactly one file
    by the email's local part or by every word of the name; ambiguous matches are not guessed."""
    local = (row.email or "").split("@")[0]
    name_tokens = _tokens(row.name or "")
    matches = [
        n
        for n in names
        if (len(local) >= 3 and local in n.lower()) or (len(name_tokens) >= 2 and name_tokens <= _tokens(Path(n).stem))
    ]
    return matches[0] if len(matches) == 1 else None


@router.post("/{job_id}/import", response_model=ImportResult)
async def run_import(
    job_id: int,
    request: Request,
    file: UploadFile = File(...),
    mapping: str = Form(...),
    zip: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin", "recruiter")),
):
    demo_limit(request, "import", limit=5)
    job = _job(db, job_id)
    headers, body = read_csv(await file.read())
    columns = parse_mapping(mapping, headers)
    checks = check_rows(db, job, headers, body, columns)
    zipped = read_zip(await zip.read()) if zip is not None else {}

    imported, queued = 0, False
    skipped: list[dict] = []
    for row in checks:
        if row.status != "ready":
            skipped.append({"row": row.row, "reason": row.problems[-1] if row.problems else row.status})
            continue
        applicant = Applicant(
            name=row.name,
            email=row.email,
            phone=row.phone,
            cgpa=row.cgpa,
            graduation_year=row.graduation_year,
            skills=row.skills or None,
        )
        zipped_name = match_zip_file(row, list(zipped)) if zipped else None
        data = zipped[zipped_name] if zipped_name else None
        try:
            cand, was_queued = await ingest(
                db,
                job,
                data,
                zipped_name or "",
                "",
                actor=user,
                source="import",
                applicant=applicant,
                resume_url=None if data is not None else row.resume_link,
            )
        except IngestError as exc:
            db.rollback()
            skipped.append({"row": row.row, "reason": exc.detail})
            continue
        imported += 1
        queued = queued or was_queued
    return ImportResult(imported=imported, queued=queued, skipped=skipped)

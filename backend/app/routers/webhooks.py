"""Email intake: candidates email their resume to jobs+<job id>@<your domain>.

Mailgun receives the email, and an inbound route forwards it here as a signed multipart POST
(fields like "recipient", "sender", "subject", "Message-Id", "attachment-1", "attachment-2", plus
"timestamp", "token" and "signature"). Each resume attachment goes through the same ingestion as a
board upload, so parsing, duplicate detection and live board updates all behave the same.

Security and reliability:
  * Signature: HMAC-SHA256 of timestamp + token with the Mailgun signing key, compared in constant
    time. Without it, anyone who finds the URL could add candidates.
  * Freshness: requests older than 15 minutes are refused, so a captured request can't be replayed later.
  * Idempotency: Mailgun retries when we fail or time out. The email's Message-Id is stored with a
    unique constraint, so a retried or replayed email never adds the same candidates twice.
  * Status codes: 406 tells Mailgun "don't retry" (unknown or closed job); 2xx means handled.
"""

import hashlib
import hmac
import logging
import re
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from ..config import settings
from ..db import get_db
from ..ingest import IngestError, ingest
from ..models import InboundEmail, Job

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])

MAX_AGE_SECONDS = 15 * 60
JOB_ADDRESS = re.compile(r"\+(\d+)@")  # jobs+12@hire.example.com -> job 12
MAX_ATTACHMENTS = 10


def valid_signature(timestamp: str, token: str, signature: str, now: float | None = None) -> bool:
    if not (timestamp and token and signature and settings.mailgun_signing_key):
        return False
    try:
        age = abs((now or time.time()) - int(timestamp))
    except ValueError:
        return False
    if age > MAX_AGE_SECONDS:
        return False
    expected = hmac.new(
        settings.mailgun_signing_key.encode(), f"{timestamp}{token}".encode(), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


def _job_id_from(recipient: str) -> int | None:
    # A forwarded email can list several recipients; the first jobs+<id> address wins.
    match = JOB_ADDRESS.search(recipient or "")
    return int(match.group(1)) if match else None


@router.post("/mailgun/inbound")
async def mailgun_inbound(request: Request, db: Session = Depends(get_db)):
    if not settings.mailgun_signing_key:
        raise HTTPException(status_code=503, detail="Email intake is not configured")

    form = await request.form()
    if not valid_signature(form.get("timestamp", ""), form.get("token", ""), form.get("signature", "")):
        raise HTTPException(status_code=401, detail="Invalid signature")

    recipient = str(form.get("recipient", ""))
    sender = str(form.get("sender", "") or form.get("from", ""))[:255]
    subject = str(form.get("subject", ""))[:255]
    # Message-Id is the email's own unique id; fall back to the signed token if it's missing.
    message_id = str(form.get("Message-Id") or form.get("message-id") or f"token:{form.get('token')}")[:255]

    if db.scalar(select(InboundEmail).where(InboundEmail.message_id == message_id)):
        return {"status": "duplicate", "message_id": message_id}

    job_id = _job_id_from(recipient)
    job = db.get(Job, job_id) if job_id is not None else None
    record = InboundEmail(message_id=message_id, job_id=job.id if job else None, sender=sender, subject=subject)
    db.add(record)
    try:
        db.commit()  # claim the message id first: a concurrent retry now fails here, not later
    except IntegrityError:
        db.rollback()
        return {"status": "duplicate", "message_id": message_id}

    if job is None or job.status != "open":
        record.status = "rejected: unknown or closed job"
        db.commit()
        # 406 = Mailgun won't retry: retrying can't make an unknown job exist.
        return JSONResponse(status_code=406, content={"status": "rejected", "detail": "Unknown or closed job"})

    attachments = [
        value
        for key, value in form.multi_items()
        if key.startswith("attachment-") and isinstance(value, UploadFile)
    ][:MAX_ATTACHMENTS]
    if not attachments:
        record.status = "no attachment"
        db.commit()
        return {"status": "no_attachment", "message_id": message_id}

    results = []
    for upload in attachments:
        data = await upload.read()
        try:
            cand, queued = await ingest(
                db, job, data, upload.filename or "", upload.content_type or "", actor=None, source="email"
            )
            results.append({"file": upload.filename, "candidate_id": cand.id, "queued": queued})
        except IngestError as exc:
            # One bad attachment (a cover letter .docx, a duplicate) mustn't drop the others.
            db.rollback()
            results.append({"file": upload.filename, "error": exc.detail})

    added = sum(1 for r in results if "candidate_id" in r)
    record.status = f"added {added} of {len(results)}"
    db.commit()
    log.info("Email intake %s for job %s: %s", message_id, job.id, record.status)
    return {"status": "processed", "message_id": message_id, "results": results}

"""Background work run by the RQ worker (`rq worker parsing --url $REDIS_URL`).

The worker is a separate process with no WebSockets, so it reports results through Redis pub/sub
(events.publish_from_worker); every API instance forwards them to the boards it serves.
"""

import logging
from pathlib import Path

from sqlalchemy.exc import IntegrityError

from .config import settings
from .db import SessionLocal
from .downloads import DownloadError, download_resume
from .events import publish_from_worker
from .ingest import (
    apply_parse,
    candidate_event,
    delete_file,
    duplicate_message,
    find_duplicate,
    mark_without_resume,
    store_file,
)
from .models import Candidate
from .parsing import ExtractionError, extract_text, file_kind, parse_resume

log = logging.getLogger(__name__)

WORKER = "HireLoop parser"


def process_candidate(candidate_id: int, publish=publish_from_worker) -> str:
    """Extract, parse, de-duplicate and score one pending candidate. Returns what happened.

    Idempotent: RQ retries a job if a worker dies halfway, so a candidate that is no longer
    "pending" (already done, failed, or deleted by a recruiter meanwhile) is left alone.
    """
    db = SessionLocal()
    try:
        cand = db.get(Candidate, candidate_id)
        if cand is None or cand.parse_status != "pending":
            return "skipped"
        job = cand.job

        if not cand.resume_file and cand.resume_url:
            # An imported row with a resume link: fetch it here, off the API's request path.
            try:
                data, filename, content_type = download_resume(cand.resume_url)
                file_kind(content_type, filename)
                cand.resume_file = store_file(data, filename)
            except (DownloadError, ExtractionError):
                mark_without_resume(cand, job, "resume_download_failed")
                db.commit()
                db.refresh(cand)
                publish(cand.job_id, candidate_event("candidate_updated", cand, WORKER))
                return "no_resume"

        try:
            data = (Path(settings.upload_dir) / (cand.resume_file or "")).read_bytes()
            text = extract_text(data, "", cand.resume_file or "")
        except (ExtractionError, OSError) as exc:
            cand.parse_status = "failed"
            cand.parse_error = str(exc) if isinstance(exc, ExtractionError) else "The uploaded file could not be read."
            db.commit()
            db.refresh(cand)
            publish(cand.job_id, candidate_event("candidate_updated", cand, WORKER))
            return "failed"

        parsed = parse_resume(text)
        duplicate = find_duplicate(db, cand.job_id, parsed.email, parsed.phone, text, exclude_id=cand.id)
        if duplicate:
            detail = duplicate_message(*duplicate)
            job_id, stored = cand.job_id, cand.resume_file
            db.delete(cand)
            db.commit()
            delete_file(stored)
            publish(job_id, {"type": "upload_rejected", "candidate_id": candidate_id, "detail": detail, "by": WORKER})
            return "duplicate"

        apply_parse(cand, job, parsed, text)
        try:
            db.commit()
        except IntegrityError:
            # The unique (job, email) index caught a duplicate the check above couldn't see yet
            # (the same person being parsed by another worker at the same moment).
            db.rollback()
            cand = db.get(Candidate, candidate_id)
            job_id, stored = cand.job_id, cand.resume_file
            db.delete(cand)
            db.commit()
            delete_file(stored)
            publish(
                job_id,
                {
                    "type": "upload_rejected",
                    "candidate_id": candidate_id,
                    "detail": "This person is already on this board (same email).",
                    "by": WORKER,
                },
            )
            return "duplicate"
        db.refresh(cand)
        publish(cand.job_id, candidate_event("candidate_updated", cand, WORKER))
        return "done"
    except Exception:
        # Anything unexpected: mark the card failed so it doesn't sit on "parsing" forever.
        log.exception("Parsing candidate %s crashed", candidate_id)
        db.rollback()
        cand = db.get(Candidate, candidate_id)
        if cand is not None and cand.parse_status == "pending":
            cand.parse_status = "failed"
            cand.parse_error = "Something went wrong while reading this resume. Delete the card and try again."
            db.commit()
            db.refresh(cand)
            publish(cand.job_id, candidate_event("candidate_updated", cand, WORKER))
        return "error"
    finally:
        db.close()

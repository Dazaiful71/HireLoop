"""Things on a candidate a person should look at. Worked out when the card is read, so they are
always current (e.g. fixing a CGPA clears its mismatch alert immediately)."""

from .config import settings

CGPA_TOLERANCE = 0.05  # "8.2" typed vs "8.19" on the resume is not a disagreement


def _alert(code: str, message: str) -> dict:
    return {"code": code, "message": message}


def candidate_alerts(cand) -> list[dict]:
    alerts: list[dict] = []
    warnings = set(cand.warnings or [])

    if cand.typed_cgpa is not None and cand.cgpa is not None and abs(cand.typed_cgpa - cand.cgpa) > CGPA_TOLERANCE:
        alerts.append(_alert("cgpa_mismatch", f"CGPA mismatch: typed {cand.typed_cgpa:g}, resume says {cand.cgpa:g}"))
    if (
        cand.typed_graduation_year is not None
        and cand.graduation_year is not None
        and cand.typed_graduation_year != cand.graduation_year
    ):
        alerts.append(
            _alert(
                "graduation_year_mismatch",
                f"Graduation year mismatch: typed {cand.typed_graduation_year}, resume says {cand.graduation_year}",
            )
        )
    if "instructions_in_resume" in warnings:
        alerts.append(
            _alert(
                "instructions_in_resume",
                "The resume contains text aimed at AI tools (e.g. \"ignore previous instructions\"). Read it yourself.",
            )
        )
    if "resume_download_failed" in warnings:
        alerts.append(
            _alert("resume_download_failed", "The resume link couldn't be downloaded. Is the file shared publicly?")
        )
    if cand.parse_status == "done" and not cand.resume_file and not cand.resume_text:
        alerts.append(_alert("no_resume", "No resume attached"))
    if (
        settings.gemini_api_key
        and cand.parse_status == "done"
        and cand.resume_text
        and cand.semantic_score is None
        and cand.job is not None
        and cand.job.required_skills
    ):
        alerts.append(_alert("ai_fit_unavailable", "AI fit unavailable, so ranked by keyword score. Retry AI scoring."))
    return alerts

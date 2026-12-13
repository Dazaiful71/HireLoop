"""Semantic match score: does the resume *describe* each required skill, even in other words?

The keyword score only counts skills written by name, so "built APIs with Flask" gets no credit
for a job asking for "rest api". Here every required skill the keyword pass did not find is
compared, using Gemini embeddings, with every line of the resume. If the most similar line is close
enough (cosine similarity >= settings.semantic_threshold) the skill counts, and that line is kept
as evidence, so a recruiter can see *why* the score is what it is instead of trusting a number.
"""

import logging
import time

from ..config import settings
from . import gemini
from .parser import canonical_skills

log = logging.getLogger(__name__)

RETRY_DELAY_SECONDS = 1.0
MAX_LINES = 80  # cost/latency guard: a resume rarely needs more lines than this to show its skills
MIN_LINE_CHARS = 12  # skip headings, dates and lone words; they match everything a little


def _evidence_lines(resume_text: str) -> list[str]:
    seen, lines = set(), []
    for line in resume_text.split("\n"):
        line = " ".join(line.split())
        if len(line) >= MIN_LINE_CHARS and line.lower() not in seen:
            seen.add(line.lower())
            lines.append(line[:300])
        if len(lines) == MAX_LINES:
            break
    return lines


def semantic_match(
    resume_text: str, candidate_skills: list[str], required_skills: list[str]
) -> tuple[int | None, list[dict] | None]:
    """Return (score 0-100, evidence per required skill), or (None, None) when unavailable."""
    required = canonical_skills(required_skills)
    if not settings.gemini_api_key or not required:
        return None, None

    have = set(canonical_skills(candidate_skills))
    results = {s: {"skill": s, "matched": True, "similarity": 1.0, "evidence": "Listed by name"} for s in required if s in have}
    missing = [s for s in required if s not in have]
    lines = _evidence_lines(resume_text)

    if missing and lines:
        vectors = None
        for attempt in range(2):  # one automatic retry: most failures are a brief network or quota blip
            try:
                vectors = gemini.embed(missing + lines)
                break
            except Exception as exc:  # network, quota, bad response: the keyword score still stands
                log.warning("Semantic scoring attempt %s failed: %s", attempt + 1, exc)
                if attempt == 0:
                    time.sleep(RETRY_DELAY_SECONDS)
        if vectors is None:
            return None, None
        skill_vecs, line_vecs = vectors[: len(missing)], vectors[len(missing) :]
        for skill, svec in zip(missing, skill_vecs):
            best_line, best_sim = max(
                ((line, gemini.cosine(svec, lvec)) for line, lvec in zip(lines, line_vecs)),
                key=lambda pair: pair[1],
            )
            matched = best_sim >= settings.semantic_threshold
            results[skill] = {
                "skill": skill,
                "matched": matched,
                "similarity": round(best_sim, 3),
                "evidence": best_line if matched else "",
            }
    else:
        for skill in missing:
            results[skill] = {"skill": skill, "matched": False, "similarity": 0.0, "evidence": ""}

    evidence = [results[s] for s in required]
    score = round(100 * sum(1 for e in evidence if e["matched"]) / len(required))
    return score, evidence

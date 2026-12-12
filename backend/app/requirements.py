"""Job eligibility requirements: minimum CGPA, minimum experience, graduation years, must-have items.

Guardrail by design: HireLoop never rejects anyone automatically. Each requirement gives one of
three results, and the recruiter decides:
  pass     the resume clearly meets it
  fail     the resume clearly doesn't (e.g. CGPA 6.8 against a 7.0 cutoff)
  unknown  the resume doesn't say (no CGPA written, GPA on a 4-point scale, ...)

"Unknown" is never treated as "fail": missing information is a reason to look, not to reject.
Eligibility is computed when a candidate is read, not stored, so editing a job's requirements or
fixing a candidate's CGPA updates every card immediately.
"""

import re

from .parsing.parser import canonical_skill

# Common must-have items and the words that count as evidence for them. Anything else is
# searched for as written ("AWS certification" -> the words "aws certification").
MUST_HAVE_SYNONYMS = {
    "internship": ["internship", "intern"],
    "hackathon": ["hackathon", "hackfest", "codefest", "ideathon", "hack day"],
    "certification": ["certification", "certificate", "certified"],
    "open source": ["open source", "open-source", "github contributions", "gsoc"],
    "research paper": ["research paper", "publication", "published", "ieee", "springer"],
    "project": ["project"],
}


def _norm_item(item: str) -> str:
    return " ".join(item.lower().split())


def evidence_terms(item: str) -> list[str]:
    key = _norm_item(item)
    if key.endswith("s") and key[:-1] in MUST_HAVE_SYNONYMS:  # "internships", "hackathons"
        key = key[:-1]
    return MUST_HAVE_SYNONYMS.get(key, [key, canonical_skill(key)])


def find_evidence(item: str, resume_text: str) -> str | None:
    """The first resume line that mentions the item (word boundaries, plural allowed)."""
    terms = [t for t in dict.fromkeys(evidence_terms(item)) if t]
    patterns = [re.compile(r"(?<![\w])" + re.escape(t) + r"(?:s|es)?(?![\w])", re.I) for t in terms]
    for line in resume_text.split("\n"):
        if any(p.search(line) for p in patterns):
            return " ".join(line.split())[:200]
    return None


def evaluate(requirements: dict | None, cand) -> dict:
    """{"status": "none" | "eligible" | "needs_review" | "not_eligible", "checks": [...]}"""
    req = requirements or {}
    checks: list[dict] = []

    min_cgpa = req.get("min_cgpa")
    if min_cgpa is not None:
        if cand.cgpa is None:
            checks.append(_check(f"CGPA ≥ {min_cgpa:g}", "unknown", "No CGPA on a 10-point scale found"))
        else:
            result = "pass" if cand.cgpa >= min_cgpa else "fail"
            checks.append(_check(f"CGPA ≥ {min_cgpa:g}", result, f"CGPA {cand.cgpa:g}"))

    min_years = req.get("min_years")
    if min_years is not None:
        label = f"Experience ≥ {min_years:g} yr"
        if cand.years_experience is None:
            checks.append(_check(label, "unknown", "Experience not stated"))
        else:
            result = "pass" if cand.years_experience >= min_years else "fail"
            checks.append(_check(label, result, f"{cand.years_experience:g} yrs"))

    years = req.get("graduation_years") or []
    if years:
        label = "Graduating " + " / ".join(str(y) for y in years)
        if cand.graduation_year is None:
            checks.append(_check(label, "unknown", "Graduation year not found"))
        else:
            result = "pass" if cand.graduation_year in years else "fail"
            checks.append(_check(label, result, f"Graduates {cand.graduation_year}"))

    for item in req.get("must_have") or []:
        evidence = find_evidence(item, cand.resume_text or "")
        # Not finding a word is weaker evidence than a CGPA below the cutoff: the resume may say it
        # differently. So a missing must-have is "unknown" (look at it), never "fail".
        if evidence:
            checks.append(_check(f"Has: {item}", "pass", evidence))
        else:
            checks.append(_check(f"Has: {item}", "unknown", "Not mentioned on the resume"))

    if not checks or cand.parse_status != "done":
        status = "none" if not checks else "needs_review"
    elif any(c["result"] == "fail" for c in checks):
        status = "not_eligible"
    elif any(c["result"] == "unknown" for c in checks):
        status = "needs_review"
    else:
        status = "eligible"
    return {"status": status, "checks": checks}


def _check(requirement: str, result: str, detail: str) -> dict:
    return {"requirement": requirement, "result": result, "detail": detail}

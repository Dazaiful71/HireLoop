"""Eligibility requirements: CGPA, experience, graduation year and must-have items.
They flag candidates for the recruiter and never reject anyone automatically."""

from types import SimpleNamespace

import pytest

from app.config import settings
from app.parsing import parser as parser_mod
from app.parsing.academics import extract_cgpa, extract_graduation_year
from app.requirements import evaluate, find_evidence

from .conftest import auth_header, upload

ASHA = """Asha Rao
asha@x.io
+91 90000 11111
B.Tech Computer Engineering, SPIT (2023 - 2027) | CGPA: 8.4/10
Intern at Acme Labs (Summer 2025)
Winner, Smart India Hackathon 2024
Skills: Python, FastAPI"""

RAVI = """Ravi Kumar
ravi@x.io
+91 90000 22222
B.Tech IT, VJTI (2023 - 2027) | CGPA: 6.8/10
Skills: Python"""

MEENA = """Meena Shah
meena@x.io
+91 90000 33333
Skills: Python, Docker"""

RULES = {"min_cgpa": 7, "graduation_years": [2027], "must_have": ["internship", "hackathon"]}


# --- extraction ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, cgpa",
    [
        ("B.Tech -- CGPA: 8.19/10.0", 8.19),
        ("CGPA 8.2", 8.2),
        ("C.G.P.A - 7.5 / 10", 7.5),
        ("CPI: 9.1", 9.1),
        ("GPA 3.6/4.0", None),  # other scale: not converted, shown as unknown
        ("Percentage: 82%", None),  # never converted to a CGPA
        ("CGPA: 82", None),
    ],
)
def test_cgpa_extraction(text, cgpa):
    assert extract_cgpa(text) == cgpa


def test_graduation_year_comes_from_education_lines_only():
    assert extract_graduation_year("SPIT, B.Tech (2023 - 2027)\nIntern, Acme 2024 - 2025") == 2027
    assert extract_graduation_year("Software Engineer, 2023 - 2025") is None
    assert extract_graduation_year("Class of 2028") == 2028
    assert extract_graduation_year("Expected graduation: 2026") == 2026


def test_llm_gaps_in_cgpa_are_filled_by_rules(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "fake-key")
    monkeypatch.setattr(parser_mod, "parse_with_llm", lambda _t: parser_mod.ParsedResume(name="Asha Rao", parsed_by="llm"))
    parsed = parser_mod.parse_resume(ASHA)
    assert parsed.parsed_by == "llm" and parsed.cgpa == 8.4 and parsed.graduation_year == 2027


def test_llm_values_outside_the_scale_are_dropped():
    assert parser_mod.ParsedResume(cgpa=82, graduation_year=27).cgpa is None
    assert parser_mod.ParsedResume(graduation_year=27).graduation_year is None


# --- evaluation ----------------------------------------------------------------------------


def _cand(**kw):
    base = {"cgpa": None, "years_experience": None, "graduation_year": None, "resume_text": "", "parse_status": "done"}
    return SimpleNamespace(**{**base, **kw})


def test_missing_information_is_unknown_not_fail():
    result = evaluate({"min_cgpa": 7}, _cand())
    assert result["status"] == "needs_review" and result["checks"][0]["result"] == "unknown"


def test_clear_miss_is_not_eligible():
    result = evaluate({"min_cgpa": 7, "min_years": 1}, _cand(cgpa=6.8, years_experience=2))
    assert result["status"] == "not_eligible"
    assert [c["result"] for c in result["checks"]] == ["fail", "pass"]


def test_no_requirements_means_no_flag():
    assert evaluate(None, _cand())["status"] == "none"
    assert evaluate({}, _cand())["status"] == "none"


def test_must_have_evidence_uses_word_boundaries_and_synonyms():
    assert find_evidence("internship", "Summer intern at Acme") == "Summer intern at Acme"
    assert find_evidence("internships", "Internship: Acme") == "Internship: Acme"
    assert find_evidence("internship", "Worked on internal tools") is None  # "internal" isn't "intern"
    assert find_evidence("hackathon", "Finalist, HackFest 2024") == "Finalist, HackFest 2024"
    assert find_evidence("AWS certification", "AWS Certification - Cloud Practitioner")


# --- API -----------------------------------------------------------------------------------


@pytest.fixture
def strict_job(client, admin):
    resp = client.post(
        "/api/jobs", headers=admin, json={"title": "SDE Intern", "required_skills": ["Python"], "requirements": RULES}
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["requirements"]["min_cgpa"] == 7
    return resp.json()


def test_candidates_are_flagged_not_rejected(client, admin, strict_job):
    asha = upload(client, admin, strict_job["id"], text=ASHA, name="asha.txt").json()
    ravi = upload(client, admin, strict_job["id"], text=RAVI, name="ravi.txt").json()
    meena = upload(client, admin, strict_job["id"], text=MEENA, name="meena.txt").json()

    assert asha["cgpa"] == 8.4 and asha["graduation_year"] == 2027
    assert asha["eligibility"]["status"] == "eligible"
    assert ravi["eligibility"]["status"] == "not_eligible"
    failed = [c for c in ravi["eligibility"]["checks"] if c["result"] == "fail"]
    assert failed == [{"requirement": "CGPA ≥ 7", "result": "fail", "detail": "CGPA 6.8"}]
    assert meena["eligibility"]["status"] == "needs_review"
    # The guardrail: nobody was moved anywhere automatically.
    assert {c["stage"] for c in (asha, ravi, meena)} == {"applied"}

    stats = client.get(f"/api/analytics/jobs/{strict_job['id']}", headers=admin).json()
    assert stats["eligibility"] == {"eligible": 1, "not_eligible": 1, "needs_review": 1}


def test_changing_requirements_updates_every_card(client, admin, strict_job):
    ravi = upload(client, admin, strict_job["id"], text=RAVI, name="ravi.txt").json()
    resp = client.put(f"/api/jobs/{strict_job['id']}/requirements", headers=admin, json={"min_cgpa": 6.5})
    assert resp.status_code == 200 and resp.json()["requirements"]["must_have"] == []
    again = client.get(f"/api/candidates/{ravi['id']}", headers=admin).json()
    assert again["eligibility"]["status"] == "eligible"

    cleared = client.put(f"/api/jobs/{strict_job['id']}/requirements", headers=admin, json={})
    assert cleared.json()["requirements"] is None
    assert client.get(f"/api/candidates/{ravi['id']}", headers=admin).json()["eligibility"]["status"] == "none"


def test_recruiter_can_correct_a_misread_cgpa(client, admin, strict_job):
    meena = upload(client, admin, strict_job["id"], text=MEENA, name="meena.txt").json()
    fixed = client.patch(f"/api/candidates/{meena['id']}", headers=admin, json={"cgpa": 9.0, "graduation_year": 2027})
    checks = {c["requirement"]: c["result"] for c in fixed.json()["eligibility"]["checks"]}
    assert checks["CGPA ≥ 7"] == "pass" and checks["Graduating 2027"] == "pass"
    assert client.patch(f"/api/candidates/{meena['id']}", headers=admin, json={"cgpa": 82}).status_code == 422


@pytest.mark.parametrize(
    "body",
    [{"min_cgpa": 11}, {"min_years": -1}, {"graduation_years": [1800]}, {"must_have": ["x" * 61]}],
)
def test_invalid_requirements_are_refused(client, admin, strict_job, body):
    assert client.put(f"/api/jobs/{strict_job['id']}/requirements", headers=admin, json=body).status_code == 422


def test_interviewers_cannot_change_requirements(client, admin, strict_job):
    client.post(
        "/api/users",
        headers=admin,
        json={"email": "ivan@acme.io", "name": "Ivan", "password": "secret123", "role": "interviewer"},
    )
    ivan = auth_header(client, "ivan@acme.io", "secret123")
    assert client.put(f"/api/jobs/{strict_job['id']}/requirements", headers=ivan, json={}).status_code == 403


def test_ineligible_candidates_can_be_rejected_with_that_reason(client, admin, strict_job):
    ravi = upload(client, admin, strict_job["id"], text=RAVI, name="ravi.txt").json()
    resp = client.post(
        f"/api/candidates/{ravi['id']}/stage", headers=admin, json={"stage": "rejected", "reason": "doesn't meet requirements"}
    )
    assert resp.status_code == 200


def test_jobs_without_requirements_show_no_flag(client, admin, job):
    cand = upload(client, admin, job["id"]).json()
    assert cand["eligibility"]["status"] == "none" and cand["eligibility"]["checks"] == []

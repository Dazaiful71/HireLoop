"""End-to-end check of a running HireLoop (docker compose) through Nginx, like a real browser would.

    python e2e/make_resumes.py e2e/out
    python e2e/run_api.py http://localhost:8080 e2e/out

Uses the real API, Postgres, Redis, the RQ worker (OCR included) and Nginx. Gemini is used only
if GEMINI_API_KEY was set for the stack. Prints one line per check and exits non-zero on failure.
"""

import json
import sys
import time
from http.cookies import SimpleCookie
from pathlib import Path

import requests
from websockets.sync.client import connect

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8080"
FILES = Path(sys.argv[2] if len(sys.argv) > 2 else "e2e/out")
failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        failures.append(name)


class Recruiter:
    """Keeps the session cookie by hand: it's marked Secure, which `requests` won't send over plain
    http://localhost (browsers do, for localhost)."""

    def __init__(self):
        self.cookie = ""

    def call(self, method, path, csrf=True, **kw):
        headers = kw.pop("headers", {})
        if self.cookie:
            headers["Cookie"] = self.cookie
        if csrf and method != "GET":
            headers["X-HireLoop"] = "1"
        return requests.request(method, BASE + "/api" + path, headers=headers, timeout=60, **kw)

    def login(self, email, password):
        r = self.call("POST", "/auth/login", data={"username": email, "password": password})
        jar = SimpleCookie(r.headers.get("set-cookie", ""))
        if "hireloop_session" in jar:
            self.cookie = "hireloop_session=" + jar["hireloop_session"].value
        return r


def wait_until_parsed(rec, job_id, expected, timeout=180):
    deadline = time.time() + timeout
    while time.time() < deadline:
        cands = rec.call("GET", f"/jobs/{job_id}/candidates").json()
        if len(cands) >= expected and all(c["parse_status"] != "pending" for c in cands):
            return cands
        time.sleep(2)
    return rec.call("GET", f"/jobs/{job_id}/candidates").json()


def apply(job_id, pdf, **fields):
    data = {"consent": "true", **{k: v for k, v in fields.items() if k != "must_haves"}}
    data_list = list(data.items()) + [("must_haves", m) for m in fields.get("must_haves", [])]
    with open(FILES / pdf, "rb") as f:
        return requests.post(
            f"{BASE}/api/public/jobs/{job_id}/apply",
            data=data_list,
            files={"file": (pdf, f, "application/pdf")},
            timeout=60,
        )


def main() -> None:
    # The stack is up
    health = {}
    for _ in range(60):
        try:
            health = requests.get(BASE + "/api/health", timeout=5).json()
            break
        except Exception:
            time.sleep(2)
    check("API reachable through Nginx", health.get("status") == "ok", str(health))
    check("worker is running", health.get("queue", {}).get("workers", 0) >= 1, str(health.get("queue")))

    # Sign-in: cookie, httpOnly, CSRF header
    rec = Recruiter()
    rec.call("POST", "/auth/register", json={"name": "Priya Nair", "email": "priya@acme.in", "password": "s3cret-pass"})
    r = rec.login("priya@acme.in", "s3cret-pass")
    set_cookie = r.headers.get("set-cookie", "").lower()
    check("login sets an httpOnly SameSite=Strict cookie", r.ok and "httponly" in set_cookie and "samesite=strict" in set_cookie, set_cookie)
    check("cookie alone signs you in", rec.call("GET", "/auth/me").json().get("email") == "priya@acme.in")
    r = rec.call("POST", "/jobs", csrf=False, json={"title": "x"})
    check("a change without the X-HireLoop header is refused", r.status_code == 403, str(r.status_code))

    # A job with an apply page
    job = rec.call(
        "POST",
        "/jobs",
        json={
            "title": "Backend Engineer Intern",
            "department": "Engineering",
            "location": "Mumbai",
            "description": "Build APIs with Python and FastAPI.",
            "required_skills": ["python", "fastapi", "postgresql", "docker", "kubernetes"],
            "requirements": {"min_cgpa": 7, "graduation_years": [2027], "must_have": ["internship"]},
        },
    ).json()
    jid = job["id"]
    pub = requests.get(f"{BASE}/api/public/jobs/{jid}", timeout=10).json()
    check("public job page needs no login", pub.get("title") == "Backend Engineer Intern" and pub.get("accepting"))

    # Live board: open a WebSocket like the browser does (cookie + our Origin)
    ws_url = BASE.replace("http", "ws", 1) + f"/api/ws/jobs/{jid}"
    try:
        with connect(ws_url, additional_headers={"Cookie": rec.cookie, "Origin": BASE}, open_timeout=10) as _ws:
            pass
        check("board WebSocket opens with cookie + own Origin", True)
    except Exception as exc:
        check("board WebSocket opens with cookie + own Origin", False, repr(exc))
    try:
        with connect(ws_url, additional_headers={"Cookie": rec.cookie, "Origin": "https://evil.example"}, open_timeout=10) as ws:
            ws.recv(timeout=5)
        check("WebSocket from another site is refused", False, "connection stayed open")
    except Exception:
        check("WebSocket from another site is refused", True)

    # Candidates apply on the public page
    r = apply(jid, "aditi_digital.pdf", name="Aditi Kulkarni", email="aditi.kulkarni@spit.ac.in",
              cgpa="8.6", graduation_year="2027", must_haves=["internship"])
    aditi = r.json()
    check("apply: digital PDF accepted with reference + status link", r.status_code == 201 and aditi.get("reference", "").startswith("HL-"), r.text[:200])
    r = apply(jid, "aditi_digital.pdf", name="Aditi Kulkarni", email="Aditi.Kulkarni@spit.ac.in", cgpa="8.6", graduation_year="2027", must_haves=["internship"])
    check("re-applying before review replaces the resume", r.status_code == 201 and r.json().get("replaced") is True, r.text[:200])
    r = apply(jid, "rahul_scanned.pdf", name="Rahul Verma", email="rahul.verma21@gmail.com", cgpa="7.9", graduation_year="2027")
    check("apply: scanned PDF accepted", r.status_code == 201, r.text[:200])
    check("apply: missing must-have is a warning, not a block", r.status_code == 201 and any("internship" in w for w in r.json().get("warnings", [])), r.text[:200])
    r = apply(jid, "meera_injection.pdf", name="Meera Iyer", email="meera.iyer@yahoo.com", cgpa="8.9", graduation_year="2027", must_haves=["internship"])
    check("apply: resume with hidden instructions accepted (flagged later)", r.status_code == 201, r.text[:200])
    r = requests.post(f"{BASE}/api/public/jobs/{jid}/apply", data={"name": "X", "email": "x@y.com", "consent": "true"},
                      files={"file": ("cv.pdf", b"MZ\x90\x00 not a pdf", "application/pdf")}, timeout=30)
    check("apply: a renamed non-PDF is refused", r.status_code == 422, str(r.status_code))
    r = requests.post(f"{BASE}/api/public/jobs/{jid}/apply", data={"name": "X", "email": "x2@y.com"},
                      files={"file": ("cv.pdf", (FILES / "aditi_digital.pdf").read_bytes(), "application/pdf")}, timeout=30)
    check("apply: no consent, no application", r.status_code == 422, str(r.status_code))

    # Recruiter upload of a phone photo
    with open(FILES / "kabir_photo.jpg", "rb") as f:
        r = rec.call("POST", f"/jobs/{jid}/candidates", files={"file": ("kabir_photo.jpg", f, "image/jpeg")})
    check("recruiter upload of a photo accepted", r.status_code in (201, 202), r.text[:200])

    # The worker reads everything
    cands = wait_until_parsed(rec, jid, expected=4)
    by_name = {c["name"]: c for c in cands}
    check("worker finished all 4 resumes", len(cands) == 4 and all(c["parse_status"] == "done" for c in cands),
          json.dumps([(c["name"], c["parse_status"], c.get("parse_error")) for c in cands]))
    rahul = by_name.get("Rahul Verma", {})
    check("scanned PDF read with OCR (skills found)", "kubernetes" in rahul.get("skills", []), str(rahul.get("skills")))
    kabir = next((c for c in cands if "kabir" in (c.get("email") or "") or c["name"].startswith("Kabir")), {})
    check("phone photo read with OCR (name + email)", kabir.get("name") == "Kabir Singh" and kabir.get("email") == "kabir.singh@outlook.com",
          f"{kabir.get('name')} / {kabir.get('email')}")
    check("photo: graduation year from '2027 batch'", kabir.get("graduation_year") == 2027, str(kabir.get("graduation_year")))
    a = by_name.get("Aditi Kulkarni", {})
    codes = [x["code"] for x in a.get("alerts", [])]
    check("typed CGPA 8.6 vs resume 8.42 is flagged", "cgpa_mismatch" in codes, str(a.get("alerts")))
    check("typed values kept (8.6, 2027, internship)", a.get("typed_cgpa") == 8.6 and a.get("typed_must_haves") == ["internship"], str(a)[:300])
    m = by_name.get("Meera Iyer", {})
    check("hidden instructions flagged", "instructions_in_resume" in [x["code"] for x in m.get("alerts", [])], str(m.get("alerts")))
    check("Kabir (CGPA 6.8) flagged not eligible", kabir.get("eligibility", {}).get("status") == "not_eligible", str(kabir.get("eligibility")))
    fits = [c["fit_score"] for c in cands]
    check("board is ranked by fit score", fits == sorted(fits, reverse=True), str([(c["name"], c["fit_score"]) for c in cands]))

    # Status link follows the board
    st = requests.get(f"{BASE}/api/public/status/{aditi['status_token']}", timeout=10).json()
    check("status link starts at 'Received'", st.get("step") == 1, str(st))
    r = rec.call("POST", f"/candidates/{a['id']}/stage", json={"stage": "screening"})
    st = requests.get(f"{BASE}/api/public/status/{aditi['status_token']}", timeout=10).json()
    check("moving to screening shows 'Under review'", r.ok and st.get("step") == 2, str(st))
    check("status page shows no scores or notes", not ({"fit_score", "match_score", "alerts", "feedback"} & set(st)))
    r = apply(jid, "aditi_digital.pdf", name="Aditi Kulkarni", email="aditi.kulkarni@spit.ac.in", cgpa="8.6", graduation_year="2027")
    check("re-applying after review is refused", r.status_code == 409, str(r.status_code))

    # Google Form sheet import
    with open(FILES / "applicants.csv", "rb") as f:
        prev = rec.call("POST", f"/jobs/{jid}/import/preview", files={"file": ("responses.csv", f, "text/csv")})
    p = prev.json() if prev.ok else {}
    check("import preview works", prev.ok, prev.text[:300])
    mapping = p.get("mapping", {})
    check("columns guessed (name, email, phone, cgpa, year)",
          mapping.get("name") == "Full Name" and mapping.get("email") == "Email Address" and mapping.get("cgpa") == "Current CGPA"
          and mapping.get("phone") == "Contact No." and mapping.get("graduation_year") == "Year of Passing", str(mapping))
    s = p.get("summary", {})
    check("preview: 3 ready, 2 duplicates (in sheet + already on board), 1 empty row skipped",
          s.get("ready") == 3 and s.get("duplicates") == 2 and s.get("skipped") == 1, str(s))
    with open(FILES / "applicants.csv", "rb") as f:
        r = rec.call("POST", f"/jobs/{jid}/import", files={"file": ("responses.csv", f, "text/csv")}, data={"mapping": json.dumps(mapping)})
    check("import adds only the ready rows", r.ok and r.json().get("imported") == 3, r.text[:300])
    cands = rec.call("GET", f"/jobs/{jid}/candidates").json()
    arjun = next((c for c in cands if c["name"] == "Arjun Nair"), {})
    check("imported email lower-cased, '78%' not taken as a CGPA", arjun.get("email") == "arjun.nair@gmail.com" and arjun.get("typed_cgpa") is None, str(arjun)[:300])
    check("imported rows without a resume say so", "no_resume" in [x["code"] for x in arjun.get("alerts", [])], str(arjun.get("alerts")))

    # Closing the apply page
    rec.call("PATCH", f"/jobs/{jid}", json={"accepting_applications": False})
    r = apply(jid, "aditi_digital.pdf", name="New Person", email="new@person.com")
    check("closed apply page refuses applications", r.status_code == 409, str(r.status_code))

    # Rate limits work per visitor behind Nginx (two different addresses don't share a limit)
    rec.call("PATCH", f"/jobs/{jid}", json={"accepting_applications": True})
    codes = [requests.post(f"{BASE}/api/auth/login", data={"username": "nobody@acme.in", "password": "wrong-pass"}, timeout=10).status_code for _ in range(11)]
    check("11th wrong password in a row is rate limited (429)", codes[-1] == 429 and codes[0] == 401, str(codes))
    r = rec.login("priya@acme.in", "s3cret-pass")
    check("the real user can still sign in (limit is per account)", r.ok, str(r.status_code))

    print(f"\n{len(failures)} failed" if failures else "\nall checks passed")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()

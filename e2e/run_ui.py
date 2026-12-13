"""Browser end-to-end check (run after run_api.py, against the same stack):

    python e2e/run_ui.py http://localhost:8080 e2e/out

A recruiter signs in and opens the board; meanwhile a candidate applies in a separate browser and the
recruiter's board must show the new card live. Screenshots go to e2e/out/screens/.
"""

import re
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8080"
FILES = Path(sys.argv[2] if len(sys.argv) > 2 else "e2e/out")
SHOTS = FILES / "screens"
SHOTS.mkdir(parents=True, exist_ok=True)
failures: list[str] = []


def step(name, fn):
    try:
        fn()
        print("PASS " + name)
    except Exception as exc:  # keep going so one failure doesn't hide the rest
        print(f"FAIL {name}  ({' | '.join(str(exc).splitlines()[:6])[:600]})")
        failures.append(name)


with sync_playwright() as p:
    browser = p.chromium.launch()
    rec = browser.new_context(viewport={"width": 1440, "height": 900})
    page = rec.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))

    def sign_in():
        page.goto(BASE + "/login")
        page.get_by_label("Email").fill("priya@acme.in")
        page.get_by_label("Password").fill("s3cret-pass")
        page.get_by_role("button", name="Sign in").click()
        expect(page.get_by_role("heading", name="Open roles")).to_be_visible(timeout=15000)

    step("recruiter signs in (cookie session)", sign_in)

    def reload_stays_signed_in():
        page.reload()
        expect(page.get_by_role("heading", name="Open roles")).to_be_visible(timeout=15000)

    step("still signed in after reload (no localStorage token)", reload_stays_signed_in)
    step("no token in localStorage", lambda: page.evaluate("Object.keys(localStorage).length") == 0 or (_ for _ in ()).throw(AssertionError("localStorage not empty")))

    job_url = {}

    def open_board():
        page.get_by_text("Backend Engineer Intern").first.click()
        expect(page.get_by_text(re.compile(r"Live"))).to_be_visible(timeout=15000)
        expect(page.get_by_text("Aditi Kulkarni")).to_be_visible()
        job_url["id"] = page.url.rstrip("/").split("/")[-1]
        page.screenshot(path=str(SHOTS / "board.png"), full_page=True)

    step("board loads with cards and a live connection", open_board)

    def open_panel():
        page.get_by_text("Aditi Kulkarni").first.click()
        expect(page.get_by_text(re.compile("CGPA mismatch"))).to_be_visible(timeout=10000)
        page.screenshot(path=str(SHOTS / "panel.png"))
        page.get_by_role("button", name="✕").click()

    step("candidate panel shows the typed-vs-resume mismatch", open_panel)

    def candidate_applies():
        cand = browser.new_context(viewport={"width": 420, "height": 900})  # a phone-sized screen
        ap = cand.new_page()
        ap.goto(f"{BASE}/apply/{job_url['id']}")
        expect(ap.get_by_role("heading", name="Backend Engineer Intern")).to_be_visible(timeout=15000)
        ap.get_by_label("Full name").fill("Tanvi Deshmukh")
        ap.get_by_label("Email").fill("tanvi.d@example.com")
        ap.get_by_label(re.compile("CGPA")).fill("6.5")
        ap.get_by_label("Graduation year").fill("2027")
        expect(ap.get_by_text(re.compile("asks for a CGPA of at least 7"))).to_be_visible()
        ap.locator("input[type=file]").set_input_files(str(FILES / "aditi_digital.pdf"))
        ap.get_by_text(re.compile("I agree")).click()
        ap.screenshot(path=str(SHOTS / "apply_phone.png"), full_page=True)
        ap.get_by_role("button", name="Submit application").click()
        expect(ap.get_by_role("heading", name="Application received")).to_be_visible(timeout=20000)
        ap.screenshot(path=str(SHOTS / "applied_phone.png"), full_page=True)
        status_link = ap.locator(".copy-row input").input_value()
        ap.goto(status_link)
        expect(ap.get_by_text("Received")).to_be_visible(timeout=10000)
        ap.screenshot(path=str(SHOTS / "status_phone.png"), full_page=True)
        cand.close()

    step("candidate applies from a phone-sized screen and opens the status link", candidate_applies)

    def card_appears_live():
        card = page.locator(".cand-card", has_text="Tanvi Deshmukh")
        expect(card).to_have_count(1, timeout=60000)  # exactly one card, not a duplicate
        page.screenshot(path=str(SHOTS / "board_after_apply.png"), full_page=True)

    def toast_shown():
        expect(page.locator(".toast", has_text="Tanvi Deshmukh applied online")).to_be_visible(timeout=5000)

    step("the new application appears on the open board without a reload (one card)", card_appears_live)
    step("the board says who applied", toast_shown)
    step("no JavaScript errors", lambda: not errors or (_ for _ in ()).throw(AssertionError("; ".join(errors))))

    def log_out():
        page.get_by_role("button", name="Log out").click()
        expect(page.get_by_role("button", name="Sign in")).to_be_visible(timeout=10000)
        page.goto(BASE + "/")
        expect(page.get_by_role("button", name="Sign in")).to_be_visible(timeout=10000)

    step("log out clears the session", log_out)
    browser.close()

print(f"\n{len(failures)} failed" if failures else "\nall checks passed")
sys.exit(1 if failures else 0)

# HireLoop

[![CI](https://github.com/Dazaiful71/HireLoop/actions/workflows/ci.yml/badge.svg)](https://github.com/Dazaiful71/HireLoop/actions/workflows/ci.yml)

A lightweight recruitment pipeline for small teams. Drop in resumes, get structured candidate
profiles automatically, and move people through a hiring board that updates live for everyone
on the team.

**Product spec:** the problem, users, user journeys, requirements with acceptance criteria,
success metrics and competitor comparison are in [docs/PRD.md](docs/PRD.md).

## Features

- **Automatic resume parsing.** Upload PDFs, photos (OCR via Tesseract) or text files. An LLM
  (Gemini) extracts name, contact details, skills and experience; if no API key is set, or the LLM
  call fails or returns bad JSON, a rule-based parser takes over so uploads never break.
- **Match score.** Each candidate is scored against the job's required skills, and the board sorts by it.
  Skill names are normalised first ("Postgres", "ReactJS", "k8s" count as postgresql, react, kubernetes),
  so a candidate isn't ranked down for writing a skill differently from the job post.
- **Duplicate detection.** Uploading the same person twice to a job (same email, same phone number in
  any format, or an identical resume) is refused with a pointer to the existing card.
- **Original resume.** The uploaded PDF or photo opens in a new tab for signed-in users, next to the
  extracted text.
- **Live Kanban board.** Drag candidates between stages (applied → screening → interview → offer
  → hired / rejected). Every change is pushed to everyone viewing the board over WebSockets,
  with a "who's viewing" indicator and auto-reconnect.
- **Roles and auth.** JWT login with bcrypt-hashed passwords. Admins manage the team, recruiters
  manage jobs and candidates, interviewers can only view and leave feedback.
- **Interview feedback.** Assign interviewers to a candidate; each gets a "My interviews" list of
  candidates still waiting for their feedback. Feedback is blind: interviewers see other people's
  ratings only after leaving their own, so the first opinion doesn't anchor the rest.
- **Rejection reasons.** Rejecting a candidate asks for a reason from a fixed list, and Analytics shows
  why and at which stage candidates are lost.
- **Team management.** Admins can change roles and deactivate people who leave. Deactivation takes
  effect immediately: existing logins stop working and open boards are disconnected.
- **Analytics from day one.** Every stage change is logged, which powers a hiring funnel, step
  conversion rates, average days in each stage and time-to-hire.

## Stack

| Layer | Tech |
| --- | --- |
| Frontend | React 18, React Router, Vite |
| Backend | FastAPI, SQLAlchemy 2, Pydantic 2, WebSockets |
| Data | PostgreSQL (SQLite for local dev and tests) |
| AI / parsing | Gemini API, pypdf, Tesseract OCR, regex fallback parser |
| Infra | Docker Compose (Postgres + API + Nginx serving the SPA and proxying WebSockets), GitHub Actions CI |

```
Browser (React) ──► Nginx :8080 ──► /api/*      ──► FastAPI ──► PostgreSQL
                               └──► /api/ws/*   ──► WebSocket hub (per-job rooms)
```

## Run it

**With Docker (recommended)**

```bash
cp .env.example .env        # then set POSTGRES_PASSWORD and JWT_SECRET
docker compose up --build
```

Open http://localhost:8080. The first account you create becomes the workspace admin.
Sample resumes to try are in [`samples/`](samples).

**Without Docker**

```bash
# API
cd backend
python -m venv .venv && .venv/Scripts/activate   # or: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload

# Frontend (second terminal)
cd frontend
npm install
npm run dev        # http://localhost:5173, proxies /api to :8000
```

Set `GEMINI_API_KEY` to turn on LLM parsing; everything works without it.

Upgrading an existing install: new columns are added automatically on startup
(`upgrade_schema()` in `backend/app/db.py`), so no manual migration is needed.

## Tests

```bash
cd backend && pytest -q
```

46 tests cover parsing (including the edge cases below), auth and role permissions, stage moves,
analytics, live WebSocket updates, duplicate detection, skill aliases, blind feedback and
deactivation. CI runs them, builds the frontend and builds both Docker images
on every push.

## What broke (and how it was fixed)

- **Phone numbers in Indian format weren't detected.** The first regex assumed 3-4 digit groups,
  so `+91 98765 43210` (5+5) was missed. Replaced with a looser pattern plus a digit-count check.
- **Then phone numbers vanished entirely in some resumes.** The new pattern allowed `\s`, which
  includes newlines, so `2023 - 2027` on one line merged with the phone number on the next into one
  18-digit match that got rejected. Restricted it to spaces and tabs; there's a regression test.
- **The candidate panel crashed once someone left feedback.** Pydantic tried to validate the ORM
  feedback rows directly, but the response needs a flat `author_name`. Now built explicitly.
- **The funnel could widen.** Moving a candidate straight from *applied* to *interview* showed
  0 in screening but 1 in interview. The funnel now counts the furthest stage each candidate reached.
- **Skill matching gave false positives.** "go" matched "good" and "java" matched "javascript";
  skills are now matched on word boundaries.
- **Uploads froze the live board for everyone.** OCR and the Gemini call ran inside an `async`
  endpoint, blocking the event loop for up to 30 seconds, so no board updates went out during a batch
  upload. They now run in a worker thread; a test checks parsing never runs on the event loop.
- **Bulk upload showed only the last error.** With 20 files, earlier failures were overwritten. All
  failures are now listed.
- **Excel/Word exports** start with a byte-order mark and use CRLF line endings, which broke name
  detection. Text is normalised before parsing.

## Project layout

```
backend/
  app/
    main.py            FastAPI app + WebSocket endpoint
    models.py          users, jobs, candidates, feedback, stage events
    security.py        bcrypt + JWT, role checks
    parsing/           text extraction (PDF/OCR/text) and LLM + rule-based parsing
    routers/           auth, jobs, candidates, analytics
    realtime.py        per-job WebSocket rooms
  tests/
frontend/
  src/pages/           Login, Jobs, Board, MyInterviews, Analytics, Team
  src/useBoardSocket.js  live updates with reconnect + keep-alive
docker-compose.yml
```

## License

MIT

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
- **Background parsing queue.** With Redis configured, an upload returns immediately with a
  "Reading resume…" card; an RQ worker does the OCR, LLM and embedding work and the card fills in live.
  Without Redis everything still works in one process (local dev, tests).
- **Works on more than one server.** Board events go through Redis pub/sub, so viewers connected to
  different API instances (and the separate parsing worker) all reach every board.
- **Email intake.** Candidates email their resume to `jobs+<job id>@your-domain`. Mailgun forwards
  the email to a signed webhook; each attachment goes through the same parsing and duplicate checks
  as an upload. Signatures are verified (HMAC-SHA256), old requests are refused, and a retried
  email never adds a candidate twice.
- **AI fit score.** Next to the keyword match score, Gemini embeddings check whether the resume
  *describes* each required skill in other words ("built APIs with Flask" counts for "REST API").
  Every counted skill shows the resume line that earned it, so the number can be checked, not just trusted.
- **AI brief for interviewers.** A 3-sentence summary and 5 interview questions aimed at the
  candidate's skill gaps. Generated on demand and cached, so you only pay for briefs someone opens.
- **Eligibility requirements.** A job can set a minimum CGPA, minimum experience, graduation years
  and must-have items (internship, hackathon, a certification). Each candidate gets a checklist:
  pass, fail, or unknown when the resume doesn't say. Cards show "Eligible", "Not eligible" or
  "Check eligibility", and the board can be filtered by it. Guardrail: nobody is rejected
  automatically. A misread CGPA would otherwise silently drop a good candidate, so missing
  information is "check", not "fail", 4-point GPAs and percentages are never converted, and the
  recruiter can correct any value and makes every decision.
- **Measured parser accuracy.** `backend/eval` scores the parsers field by field on a labelled set
  of resumes; CI fails if the rule-based parser gets worse.

## Stack

| Layer | Tech |
| --- | --- |
| Frontend | React 18, React Router, Vite |
| Backend | FastAPI, SQLAlchemy 2, Pydantic 2, WebSockets |
| Data | PostgreSQL (SQLite for local dev and tests) |
| AI / parsing | Gemini API (parsing, embeddings, briefs), pypdf, Tesseract OCR, regex fallback parser |
| Background work | Redis, RQ worker, Redis pub/sub |
| Integrations | Mailgun inbound email webhook |
| Infra | Docker Compose (Postgres, Redis, API, worker, Nginx), single-image deploy on Render, GitHub Actions CI |

```
Browser (React) ──► Nginx :8080 ──► /api/*      ──► FastAPI ──► PostgreSQL
                               └──► /api/ws/*   ──► WebSocket hub (per-job rooms)
                                                       ▲
Mailgun ──► /api/webhooks/mailgun/inbound              │ Redis pub/sub (board events)
                                                       │
FastAPI ──► Redis queue ──► RQ worker (OCR, Gemini) ───┘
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

Set `GEMINI_API_KEY` to turn on LLM parsing, the AI fit score and AI briefs; everything works without it.
Without `REDIS_URL`, parsing runs inside the API process (no worker needed).

## Deploy (Render)

1. In Render: **New > Blueprint**, pick this repo. `render.yaml` creates the web service (one Docker
   image serving the API, WebSockets and the React app), a Postgres database and a Redis-compatible
   Key Value instance. The parsing worker runs in the same container (`RUN_WORKER=1`), because free
   plans don't include separate worker services.
2. Optionally set `GEMINI_API_KEY` and `MAILGUN_SIGNING_KEY` in the service's Environment tab.
3. Open the URL and create the first (admin) account.

Free-plan caveats: the service sleeps when idle (first request takes ~a minute), the disk is wiped
on every deploy so uploaded original files don't survive redeploys (parsed profiles do, they're in
Postgres), and the free database expires after a trial period. Object storage (S3) for files is
the next step for real use.

## Email intake (Mailgun)

1. Add a domain (or subdomain, e.g. `hire.example.com`) in Mailgun and set its MX records.
2. Create a route: match recipient `jobs\+.*@hire.example.com`, action *forward* to
   `https://<your app>/api/webhooks/mailgun/inbound`.
3. Copy the domain's **HTTP webhook signing key** into `MAILGUN_SIGNING_KEY`.
4. Emails to `jobs+12@hire.example.com` now land on job 12's board (the job id is in the URL of its board).

## Parser accuracy

```bash
cd backend
python -m eval.evaluate_parser                       # rule-based parser
GEMINI_API_KEY=... python -m eval.evaluate_parser --llm --out eval/report.md   # adds Gemini and the hybrid
```

Rule-based parser on the 14 labelled resumes in `backend/eval/dataset` (synthetic, built from the
formats that broke parsing before):

| Field | Before the fixes below | Now |
| --- | ---: | ---: |
| Name | 86% | 100% |
| Email | 100% | 100% |
| Phone | 93% | 100% |
| Years of experience | 86% | 86% |
| Skills F1 | 96% | 96% |

What the rules still miss, by design: experience written in months, "0 years" for students, and
skills outside the dictionary (Airflow, Firebase, gRPC). That is where the LLM earns its cost; run
the `--llm` comparison with your key to measure by how much.

Upgrading an existing install: new columns are added automatically on startup
(`upgrade_schema()` in `backend/app/db.py`), so no manual migration is needed.

## Tests

```bash
cd backend && pytest -q
```

Tests cover parsing (including the edge cases below), auth and role permissions, stage moves,
analytics, live WebSocket updates, duplicate detection, skill aliases, blind feedback, deactivation,
the parsing queue and worker, pub/sub dispatch, the email webhook (signatures, replays, retries,
bad attachments), the AI fit score, AI briefs and a parser-accuracy floor. Redis, Mailgun and
Gemini are replaced by fakes, so tests need no keys or services. CI runs them, builds the frontend
and builds all Docker images on every push.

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
- **A student's roll number became her phone number.** Found by the accuracy check, not by a user:
  `Roll No: 2021300045` is 10 digits and came before the real number. Lines labelled roll/registration/ID
  numbers are now skipped.
- **Names with a job title on the same line came out as "Unknown".** "Rahul Verma - Software Engineer"
  has 5 words, more than a name allows. The title after a dash or `|` is now dropped first.
- **Duplicates can only be detected after parsing.** With background parsing, the upload has already
  returned when the worker finds that the same person is on the board. The worker removes the new card
  and tells the board (`upload_rejected`), instead of silently keeping both.
- **Parsing cards could hang forever** if Redis was down when queueing. The card now says the queue
  is unavailable, and a crash inside the worker marks the card failed instead of "Reading resume…".

## Project layout

```
backend/
  app/
    main.py            FastAPI app + WebSocket endpoint (+ serves the React build in the single image)
    models.py          users, jobs, candidates, feedback, stage events, inbound emails
    security.py        bcrypt + JWT, role checks
    ingest.py          resume file -> candidate (inline, or queued for the worker)
    tasks.py           the RQ worker's job: extract, parse, de-duplicate, score
    events.py          board events: local, or through Redis pub/sub across instances
    parsing/           text extraction, LLM + rule-based parsing, semantic score, AI brief
    routers/           auth, jobs, candidates, analytics, webhooks (email intake)
    realtime.py        per-job WebSocket rooms
  eval/                parser accuracy check + labelled dataset
  tests/
frontend/
  src/pages/           Login, Jobs, Board, MyInterviews, Analytics, Team
  src/useBoardSocket.js  live updates with reconnect + keep-alive
docker-compose.yml   Postgres, Redis, API, worker, Nginx
Dockerfile           single image for hosting (API + worker + React build)
render.yaml          Render blueprint
```

## License

MIT

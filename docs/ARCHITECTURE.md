# HireLoop architecture

GitHub draws these diagrams. Each one answers a single question; the README has the same ideas as
plain-text sketches for reading in a terminal.

## 1. What runs where

```mermaid
flowchart LR
  subgraph People
    R[Recruiter / interviewer<br/>browser]
    C[Candidate<br/>browser]
    M[Mailgun]
  end
  subgraph Server
    N[Nginx<br/>serves React, proxies /api]
    A[FastAPI API<br/>REST + WebSockets]
    W[RQ worker<br/>OCR, Gemini, embeddings,<br/>Drive downloads]
  end
  subgraph Storage
    P[(Postgres<br/>jobs, candidates,<br/>stage events)]
    Q[(Redis<br/>job queue + pub/sub<br/>+ rate-limit counters)]
    F[(Disk<br/>original resumes)]
  end
  G[Gemini API]

  R -- "cookie session" --> N
  C -- "/apply, /status (no login)" --> N
  M -- "signed webhook" --> N
  N --> A
  A <--> P
  A -- "queue parse job" --> Q
  Q -- "job" --> W
  W -- "board event" --> Q
  Q -- "pub/sub" --> A
  A -- "WebSocket push" --> R
  W <--> P
  W --> G
  A --> F
  W --> F
```

## 2. How a resume gets onto a board

Four doors, one path. Every source ends in `ingest()`, so duplicate checks, parsing and scoring
behave the same whichever way a resume arrived.

```mermaid
flowchart TD
  U[Recruiter upload<br/>POST /jobs/id/candidates] --> I
  E[Email<br/>POST /webhooks/mailgun/inbound] --> I
  P[Apply page<br/>POST /public/jobs/id/apply] --> I
  S[Sheet import<br/>POST /jobs/id/import] --> I
  I{{"ingest()<br/>ingest.py"}}
  I -- "typed email/phone already on the board" --> X[409 duplicate]
  I -- "Redis configured" --> Q[Pending card + queue job<br/>202]
  I -- "no Redis" --> T
  Q --> T["parse_candidate()<br/>tasks.py"]
  T --> D[Download Drive link<br/>downloads.py]
  D --> O[Extract text<br/>pypdf, OCR if scanned]
  O --> L[Parse: Gemini JSON<br/>fallback: rules]
  L --> K[Flags: hidden instructions,<br/>typed vs resume mismatch]
  K --> F[Scores: keyword match,<br/>AI fit with evidence]
  F --> Z[Save + publish candidate_updated]
```

## 3. What the worker does with one job

```mermaid
sequenceDiagram
  participant API
  participant Redis
  participant Worker
  participant Gemini
  participant DB as Postgres
  API->>DB: insert candidate (parse_status = pending)
  API->>Redis: enqueue parse_candidate(id)
  API-->>API: return 202 with the pending card
  Redis->>Worker: job
  opt resume is a Drive link
    Worker->>Worker: download (allowlisted hosts, size cap)
  end
  Worker->>Worker: extract text (OCR for scans)
  Worker->>Gemini: parse to JSON (temperature 0)
  Worker->>Gemini: embed resume lines + required skills
  Worker->>DB: save profile and scores
  Worker->>Redis: publish candidate_updated
  Redis->>API: event
  API->>API: push to every viewer of that board
```

## 4. Live updates

```mermaid
flowchart LR
  A1[API server 1] -- publish --> R[(Redis channel<br/>hireloop:board-events)]
  W[Worker] -- publish --> R
  R -- subscribe --> A1
  R -- subscribe --> A2[API server 2]
  A1 -- "room job 7" --> B1[Browser A]
  A2 -- "room job 7" --> B2[Browser B]
```

The WebSocket handshake carries the session cookie, never a token in the URL, and is refused if
the `Origin` isn't HireLoop's own site.

## 5. Sign-in and request safety

```mermaid
sequenceDiagram
  participant B as Browser
  participant A as API
  B->>A: POST /auth/login (rate limited per IP and per account)
  A-->>B: Set-Cookie hireloop_session (httpOnly, Secure, SameSite=Strict)
  B->>A: GET /api/jobs (cookie sent automatically)
  B->>A: POST /api/candidates/5/stage + header X-HireLoop: 1
  Note over A: changes without the header are refused (403):<br/>another site can't add custom headers
```

## 6. Database

```mermaid
erDiagram
  USER ||--o{ FEEDBACK : writes
  USER }o--o{ CANDIDATE : interviews
  JOB ||--o{ CANDIDATE : has
  CANDIDATE ||--o{ FEEDBACK : receives
  CANDIDATE ||--o{ STAGE_EVENT : "moves through"
  JOB {
    int id
    string title
    text description
    json required_skills
    json requirements
    bool accepting_applications
  }
  CANDIDATE {
    int id
    int job_id
    string email "unique per job"
    string source "upload, email, portal, import"
    string parse_status
    float cgpa
    float typed_cgpa
    int typed_graduation_year
    json typed_must_haves
    int match_score
    int semantic_score
    string status_token "private status link"
    datetime consent_at
    json warnings
  }
  STAGE_EVENT {
    int candidate_id
    string from_stage
    string to_stage
    datetime at
  }
  INBOUND_EMAIL {
    string message_id "makes retries safe"
  }
```

## 7. Ranking on the board

```mermaid
flowchart LR
  C[Candidate] --> G{Parsed?}
  G -- no --> G2[Group 3: still reading]
  G -- yes --> H{AI fit worked?}
  H -- "yes, or AI not configured" --> G0[Group 1: sort by fit score]
  H -- "failed: shows Retry AI scoring" --> G1[Group 2: sorted by keyword score]
```

Fit score is the AI fit when it exists, otherwise the keyword match. A failed AI call never makes a
candidate look worse than they are: they sit in their own group with a retry button.

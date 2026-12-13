# HireLoop: Product Requirements Document

**Status:** v2 built (queue, email intake, AI fit score, AI brief, accuracy check) · **Owner:** Soham Jadhav

## 1. Problem

Small teams (startups, agencies, college clubs, placement cells) hire with a shared inbox and a
spreadsheet. That causes three concrete problems:

1. **Manual data entry.** Someone opens every resume and retypes name, contact details and skills
   into a sheet. It is slow and error-prone, and it is the first task people skip when busy.
2. **No shared, current view.** The sheet is out of date the moment two people edit it. Interviewers
   don't know who is at which stage, and candidates fall through the cracks.
3. **No numbers.** Nobody can answer "where do candidates drop off?" or "how long does a hire take?",
   so the process never improves.

Enterprise applicant tracking systems solve this but are built and priced for large companies,
and take real setup time. Small teams need the core loop without the overhead.

## 2. Users

| Persona | Goal | Pain today |
| --- | --- | --- |
| **Recruiter / hiring lead** (primary) | Move good candidates forward fast | Retyping resumes; chasing teammates for status |
| **Interviewer** | Know who to interview and record a verdict | Feedback lives in chats and gets lost |
| **Admin / founder** | Control who sees what; see if hiring is working | No access control, no metrics |

## 3. User journeys

**Recruiter: from resume pile to shortlist**
1. Creates a job with required skills.
2. Drags 20 resumes (PDFs and phone photos) into the job.
3. Sees structured profiles appear, sorted by skill match.
4. Corrects any field the parser got wrong ("Fix details").
5. Moves the top candidates to Screening; teammates see it instantly.

**Interviewer: from invite to verdict**
1. Opens the job board and sees who is in Interview.
2. Reads the candidate's parsed profile and extracted resume text.
3. Leaves a 1–5 rating and a comment. Cannot move candidates (prevents accidental changes).

**Admin: is hiring working?**
1. Invites teammates with a role.
2. Opens Analytics: funnel, stage-to-stage conversion, average days per stage, time-to-hire.

## 4. Requirements and acceptance criteria

| # | Requirement | Acceptance criteria | Priority |
| --- | --- | --- | --- |
| R1 | Upload resumes as PDF, image or text | PDF/PNG/JPG/TXT up to 5 MB accepted; other types rejected with a clear message; scanned PDFs without a text layer get a "upload as image" message, not an empty profile | Must |
| R2 | Auto-extract candidate profile | Name, email, phone, skills, years of experience extracted; works with **no** LLM key (rule-based), and uses the LLM when available | Must |
| R3 | Never let AI failure block the workflow | If the LLM errors, times out or returns invalid JSON, the rule-based result is used and the upload still succeeds | Must |
| R4 | Human correction | Recruiter can edit any parsed field; editing skills recalculates the match score | Must |
| R5 | Skill match score | Score = % of the job's required skills the candidate has; board sorts by it | Must |
| R6 | Shared live board | A stage change by one user appears for all viewers without refresh; viewer count shown; auto-reconnect after network loss | Must |
| R7 | Roles | Admin: everything + team. Recruiter: jobs and candidates. Interviewer: view + feedback only. Enforced on the server, not just hidden in the UI | Must |
| R8 | Feedback | 1–5 rating + comment per candidate, attributed to the author | Should |
| R9 | Analytics | Funnel counts never increase down the funnel (skipped stages count as passed); conversion rate; avg days per stage; time-to-hire | Should |
| R10 | One-command setup | `docker compose up` runs database, API and web app | Should |

**Explicitly out of scope for v1** (and why):
- *Candidate-facing job portal:* small teams already post on LinkedIn/Naukri; the pain is after applications arrive.
- *Email/calendar integration:* high effort, and teams already have tools for it. Revisit if users ask.
- *Automatic rejection by score:* skill keywords are a weak signal; ranking helps, auto-rejecting would hurt good candidates with unusual resumes.

## 5. Success metrics

| Metric | Why it matters | Target for a pilot team |
| --- | --- | --- |
| Time from upload to usable profile | Measures the core manual-work saving | < 10 seconds per resume |
| % of parsed profiles needing manual fixes | Parser quality; drives whether LLM parsing is worth the cost | < 20% |
| Candidates with feedback before a decision | Shows interviewers actually use it | > 80% |
| Weekly active team members | Adoption beyond the person who set it up | ≥ 3 per team |

Every stage change is stored as an event, so funnel and time-in-stage metrics are available from day one.

## 6. Competitor comparison

| | Enterprise ATS (e.g. Greenhouse, Lever) | SMB ATS (e.g. Zoho Recruit) | Spreadsheet + inbox | **HireLoop** |
| --- | --- | --- | --- | --- |
| Target user | Large hiring teams | Small/medium businesses | Anyone | Small teams, clubs, placement cells |
| Setup effort | High | Medium | None | One command |
| Resume parsing | Yes | Yes | No | Yes, with LLM + rule-based fallback and human correction |
| Live shared board | Yes | Partly | No | Yes (WebSockets) |
| Hiring analytics | Deep | Basic | None | Core funnel + time-to-hire |
| Cost | Paid, per seat | Paid tiers | Free | Free, self-hosted |

**Positioning:** the core hiring loop of an ATS (parse → rank → move → decide → measure) with zero setup cost, for teams that today use a spreadsheet.

## 7. Risks and decisions

- **LLM cost and reliability:** parsing works without an API key; the LLM is an upgrade, not a dependency.
- **Bias from keyword scoring:** the score ranks, it never rejects; humans make every stage decision.
- **Personal data in resumes:** role-based access, hashed passwords, JWT auth; uploaded files are not public.

- **AI fit score can be wrong in both directions:** it is shown next to the keyword score, never instead
  of it, and every counted skill shows the resume line that earned it. The similarity threshold is a
  setting (`SEMANTIC_THRESHOLD`) to be tuned against labelled examples, not a constant to trust.
- **AI brief cost:** generated only when someone asks, then cached. No brief is invented on failure.
- **Eligibility rules could silently exclude good candidates:** a parsing mistake (a semester SGPA read
  as the CGPA, a missing line) must not reject anyone. So rules only flag; unknown is not failure;
  4-point GPAs and percentages are not converted; recruiters can correct values; rejection stays a
  human decision with a recorded reason ("doesn't meet requirements").
- **Email intake is a public endpoint:** every request must carry a valid Mailgun signature, be
  recent (15 minutes) and have an unseen Message-Id.

## 8. v2 requirements

| # | Requirement | Acceptance criteria |
| --- | --- | --- |
| R11 | Uploads never wait for parsing | With Redis, upload returns a pending card at once (202); the card fills in live; failures show on the card |
| R12 | More than one API server | A change made through server A reaches viewers connected to server B (Redis pub/sub) |
| R13 | Email intake | Email to `jobs+<id>@domain` creates candidates from attachments; unsigned, stale or repeated requests add nothing |
| R14 | Explainable semantic score | Each required skill shows matched / not matched and the resume line used as evidence |
| R15 | AI brief | Summary + 5 questions focused on missing skills; cached; clear error when unavailable |
| R17 | Eligibility requirements | Job can set min CGPA (10-point), min years, graduation years, must-have items; each candidate shows pass / fail / unknown per rule with the evidence; board filter by eligibility; missing information is "unknown", never "fail"; no automatic rejection; editing rules or a candidate's values updates every card |
| R16 | Measured parsing quality | Field-level accuracy report; CI fails if the rule-based parser regresses |

## 9. v3 requirements

| # | Requirement | Acceptance criteria |
| --- | --- | --- |
| R18 | Candidates apply themselves | Public page per job; typed name, email, CGPA, year, must-haves + PDF; consent required; reference number and private status link; duplicate email refused, or replaces the resume if nobody has reviewed it; page can be closed per job |
| R19 | Warn, don't block | Applicants see which requirements their answers miss before and after submitting, and can still apply |
| R20 | Typed values with a check | Eligibility uses typed values first; a different value on the resume shows a mismatch alert and makes the rule "unknown" |
| R21 | Import a Google Form sheet | CSV preview before import (ready / duplicate / skipped with reason); column mapping; Drive links downloaded safely; optional ZIP matched by email or name |
| R22 | Scanned PDFs | A PDF without text is read with OCR |
| R23 | Rank by AI fit | Sort by AI fit, falling back to keyword score; a failed AI call is labelled, ranked separately and can be retried; threshold chosen with a precision/recall report |
| R24 | Stuck queue is visible | Board warns when no worker is running; old pending cards say so |
| R25 | Security hardening | httpOnly cookie + CSRF header; login and apply rate limits; WebSocket origin check, no token in URL; unique (job, email); hidden-instruction flag; Drive allowlist |

## 10. What's next

1. Deploy the hosted demo (render.yaml) and run a pilot with a college placement cell.
2. Track the success metrics above for two hiring rounds; run the `--llm` accuracy comparison on
   real (anonymised) resumes to decide whether LLM parsing is worth its cost.
3. Move uploaded files to object storage (S3) so they survive redeploys and are shared by every server.

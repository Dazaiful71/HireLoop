# HireLoop: Product Requirements Document

**Status:** v1 shipped · **Owner:** Soham Jadhav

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

## 8. What's next

1. Deploy a hosted demo and run a pilot with a college placement cell.
2. Track the success metrics above for two hiring rounds.
3. Based on pilot feedback, decide between email integration and better parsing for scanned resumes.

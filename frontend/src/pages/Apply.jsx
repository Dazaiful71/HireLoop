import { useEffect, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { api, statusLink } from "../api";

const MAX_MB = 5; // matches MAX_UPLOAD_MB on the server

/** The four steps every application goes through. Shown before applying (what to expect) and on
 *  the status page (where you are), so both pages tell the same story. */
export const STEPS = [
  { label: "Received", text: "Your application is in. You'll get a reference number and a link to check progress." },
  { label: "Under review", text: "The team reads your resume. A person looks at every application." },
  { label: "Interview", text: "If it's a fit, the team contacts you directly to set up a conversation." },
  { label: "Decision made", text: "You hear back by email either way." },
];

export function StepTrack({ current = 0, compact = false }) {
  return (
    <ol className={`track ${compact ? "compact" : ""}`}>
      {STEPS.map((s, i) => {
        const n = i + 1;
        const state = current === 0 ? "todo" : n < current ? "done" : n === current ? "current" : "todo";
        return (
          <li key={s.label} className={state}>
            <span className="dot">{state === "done" ? "✓" : n}</span>
            <div>
              <b>{s.label}</b>
              {!compact && <p>{s.text}</p>}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

/** "CGPA 7 or above", "2027 graduates", ... in the words a student would use. */
function requirementLines(req) {
  if (!req) return [];
  const out = [];
  if (req.min_cgpa != null) out.push(`CGPA of ${req.min_cgpa} or above`);
  if (req.min_years != null && req.min_years > 0) out.push(`At least ${req.min_years} years of experience`);
  if (req.graduation_years?.length) out.push(`Graduating in ${req.graduation_years.join(" or ")}`);
  (req.must_have || []).forEach((m) => out.push(m.charAt(0).toUpperCase() + m.slice(1)));
  return out;
}

/** The same checks the server runs, shown live so applicants know before they submit. They can still apply. */
function warningsFor(job, form) {
  const req = job.requirements || {};
  const out = [];
  const cgpa = parseFloat(form.cgpa);
  if (req.min_cgpa != null && !Number.isNaN(cgpa) && cgpa < req.min_cgpa)
    out.push(`This role asks for a CGPA of at least ${req.min_cgpa}; you entered ${cgpa}.`);
  const year = parseInt(form.graduation_year, 10);
  if (req.graduation_years?.length && !Number.isNaN(year) && !req.graduation_years.includes(year))
    out.push(`This role is for the ${req.graduation_years.join(", ")} batch; you entered ${year}.`);
  return out;
}

const sizeText = (bytes) => (bytes > 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.ceil(bytes / 1024)} KB`);

export function PublicFrame({ children, wide = false }) {
  return (
    <div className={`public-page ${wide ? "wide" : ""}`}>
      <header className="public-brand">
        <span className="brand-mark">H</span>
        <span>
          Hire<span className="brand-accent">Loop</span>
        </span>
      </header>
      {children}
      <footer className="public-foot muted small">Applications are reviewed by people. Nobody is rejected automatically.</footer>
    </div>
  );
}

function ResumeDrop({ file, error, onPick }) {
  const input = useRef();
  const [over, setOver] = useState(false);
  return (
    <div
      className={`dropzone ${file ? "has-file" : ""} ${over ? "over" : ""}`}
      onClick={() => input.current.click()}
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        onPick(e.dataTransfer.files[0]);
      }}
      role="button"
      tabIndex={0}
      onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && input.current.click()}
    >
      <input
        ref={input}
        type="file"
        accept="application/pdf,.pdf"
        aria-label="Resume (PDF)"
        onChange={(e) => onPick(e.target.files[0])}
      />
      {file ? (
        <>
          <span className="file-icon">PDF</span>
          <span className="file-name">{file.name}</span>
          <span className="muted small">{sizeText(file.size)} · click to change</span>
        </>
      ) : (
        <>
          <b>Drop your resume here, or click to choose</b>
          <span className="muted small">PDF, up to {MAX_MB} MB</span>
        </>
      )}
      {error && <span className="drop-error">{error}</span>}
    </div>
  );
}

export default function Apply() {
  const { jobId } = useParams();
  const [job, setJob] = useState(null);
  const [loadError, setLoadError] = useState("");
  const [form, setForm] = useState({ name: "", email: "", phone: "", cgpa: "", graduation_year: "", must_haves: [] });
  const [file, setFile] = useState(null);
  const [fileError, setFileError] = useState("");
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    api.publicJob(jobId).then(setJob).catch((e) => setLoadError(e.message));
  }, [jobId]);

  if (loadError)
    return (
      <PublicFrame>
        <div className="card public-card">{loadError}</div>
      </PublicFrame>
    );
  if (!job)
    return (
      <PublicFrame>
        <div className="muted">Loading…</div>
      </PublicFrame>
    );

  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });
  const toggleMust = (item) =>
    setForm((f) => ({
      ...f,
      must_haves: f.must_haves.includes(item) ? f.must_haves.filter((x) => x !== item) : [...f.must_haves, item],
    }));

  const pickFile = (f) => {
    setFileError("");
    if (!f) return;
    if (f.type !== "application/pdf" && !f.name.toLowerCase().endsWith(".pdf"))
      return setFileError("Please choose a PDF. Most editors can save or export as PDF.");
    if (f.size > MAX_MB * 1024 * 1024) return setFileError(`This file is ${sizeText(f.size)}. Please keep it under ${MAX_MB} MB.`);
    setFile(f);
  };

  const submit = async (e) => {
    e.preventDefault();
    if (!file) return setFileError("Please attach your resume.");
    setBusy(true);
    setError("");
    const body = new FormData();
    Object.entries(form).forEach(([k, v]) => {
      if (k === "must_haves") v.forEach((m) => body.append("must_haves", m));
      else body.append(k, v);
    });
    body.append("consent", consent ? "true" : "false");
    body.append("file", file);
    try {
      setDone(await api.apply(jobId, body));
    } catch (err) {
      setError(
        err.status === 429 && err.retryAfter
          ? `${err.message} (try again in about ${Math.ceil(err.retryAfter / 60)} min)`
          : err.message,
      );
    } finally {
      setBusy(false);
    }
  };

  const requirements = requirementLines(job.requirements);
  const live = warningsFor(job, form);
  const musts = job.requirements?.must_have || [];
  const missingMusts = musts.filter((m) => !form.must_haves.includes(m));
  const showWarnings = live.length > 0 || (missingMusts.length > 0 && (form.cgpa || form.graduation_year));

  return (
    <PublicFrame wide>
      <div className="apply-layout">
        <section className="job-side">
          <div className="job-meta">{[job.department, job.location].filter(Boolean).join(", ") || "Open role"}</div>
          <h1 className="job-hero">{job.title}</h1>
          {job.description && <p className="job-description">{job.description}</p>}

          {(job.required_skills.length > 0 || requirements.length > 0) && (
            <div className="job-block">
              <h2>What the team looks for</h2>
              {job.required_skills.length > 0 && (
                <div className="chips">
                  {job.required_skills.map((s) => (
                    <span key={s} className="chip skill">
                      {s}
                    </span>
                  ))}
                </div>
              )}
              {requirements.length > 0 && (
                <ul className="req-list">
                  {requirements.map((r) => (
                    <li key={r}>{r}</li>
                  ))}
                </ul>
              )}
            </div>
          )}

          <div className="job-block">
            <h2>{done ? "Where your application is" : "What happens after you apply"}</h2>
            <StepTrack current={done ? 1 : 0} />
          </div>
        </section>

        <aside className="form-side">
          {done ? (
            <div className="card form-card done-card">
              <div className="success-mark">✓</div>
              <h2>{done.replaced ? "Application updated" : "Application received"}</h2>
              <p className="muted">
                {done.replaced
                  ? "We replaced your earlier application with this one."
                  : `Thanks for applying for ${done.job_title}.`}
              </p>
              <div className="ticket">
                <span className="muted small">Your reference</span>
                <b>{done.reference}</b>
              </div>
              <label>
                Your private status link
                <small>Bookmark it. Anyone with this link can see where your application is.</small>
                <div className="copy-row">
                  <input readOnly value={statusLink(done.status_token)} onFocus={(e) => e.target.select()} />
                  <button
                    type="button"
                    onClick={() => navigator.clipboard?.writeText(statusLink(done.status_token)).then(() => setCopied(true))}
                  >
                    {copied ? "Copied" : "Copy"}
                  </button>
                </div>
              </label>
              {done.warnings.length > 0 && (
                <div className="notice">
                  <b>Heads up</b>
                  <ul>
                    {done.warnings.map((w) => (
                      <li key={w}>{w}</li>
                    ))}
                  </ul>
                  The team will still look at your application.
                </div>
              )}
              <p className="muted small">
                Sent the wrong file? Apply again with the same email before the team starts reviewing, and the new
                resume replaces the old one.
              </p>
            </div>
          ) : !job.accepting ? (
            <div className="card form-card">
              <h2>Applications are closed</h2>
              <p className="muted">This role isn't accepting applications right now.</p>
            </div>
          ) : (
            <form className="card form-card apply-form" onSubmit={submit}>
              <h2>Apply for this role</h2>

              <fieldset>
                <legend>About you</legend>
                <label>
                  Full name
                  <input value={form.name} onChange={set("name")} required maxLength={120} autoComplete="name" />
                </label>
                <label>
                  Email
                  <input type="email" value={form.email} onChange={set("email")} required autoComplete="email" />
                </label>
                <label>
                  Phone <small>(optional)</small>
                  <input value={form.phone} onChange={set("phone")} maxLength={40} autoComplete="tel" />
                </label>
              </fieldset>

              <fieldset>
                <legend>Academics</legend>
                <div className="two-up">
                  <label>
                    CGPA <small>(out of 10)</small>
                    <input type="number" step="0.01" min="0.01" max="10" value={form.cgpa} onChange={set("cgpa")} />
                  </label>
                  <label>
                    Graduation year
                    <input type="number" min="1950" max="2100" value={form.graduation_year} onChange={set("graduation_year")} />
                  </label>
                </div>
                {musts.length > 0 && (
                  <div className="musts">
                    <span className="musts-label">Tick what applies to you</span>
                    {musts.map((m) => (
                      <label key={m} className="check">
                        <input type="checkbox" checked={form.must_haves.includes(m)} onChange={() => toggleMust(m)} />
                        {m.charAt(0).toUpperCase() + m.slice(1)}
                      </label>
                    ))}
                    <small className="muted">Make sure your resume mentions it too.</small>
                  </div>
                )}
              </fieldset>

              {showWarnings && (
                <div className="notice">
                  <b>You may not meet every requirement</b>
                  <ul>
                    {live.map((w) => (
                      <li key={w}>{w}</li>
                    ))}
                    {missingMusts.map((m) => (
                      <li key={m}>Not ticked: {m}</li>
                    ))}
                  </ul>
                  You can still apply; the team decides.
                </div>
              )}

              <fieldset>
                <legend>Resume</legend>
                <ResumeDrop file={file} error={fileError} onPick={pickFile} />
              </fieldset>

              <label className="check consent">
                <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} required />
                <span>
                  I agree that this company can store my resume and details to review this application. My resume
                  may be read by an AI service to fill in my details and compare it with the role; people make every
                  decision.
                </span>
              </label>

              {error && <div className="error">{error}</div>}
              <button className="submit" disabled={busy || !consent}>
                {busy ? "Sending…" : "Submit application"}
              </button>
            </form>
          )}
        </aside>
      </div>
    </PublicFrame>
  );
}

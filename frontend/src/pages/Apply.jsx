import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api, statusLink } from "../api";

const MAX_MB = 5; // matches MAX_UPLOAD_MB on the server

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

export function PublicFrame({ children }) {
  return (
    <div className="public-page">
      <div className="public-brand">
        <span className="brand-mark">H</span>
        <span>
          Hire<span className="brand-accent">Loop</span>
        </span>
      </div>
      {children}
      <footer className="public-foot muted small">Applications are reviewed by people. Nobody is rejected automatically.</footer>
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

  if (loadError) return <PublicFrame><div className="card public-card">{loadError}</div></PublicFrame>;
  if (!job) return <PublicFrame><div className="muted">Loading…</div></PublicFrame>;

  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });
  const toggleMust = (item) =>
    setForm((f) => ({
      ...f,
      must_haves: f.must_haves.includes(item) ? f.must_haves.filter((x) => x !== item) : [...f.must_haves, item],
    }));

  const pickFile = (f) => {
    setFileError("");
    setFile(null);
    if (!f) return;
    if (f.type !== "application/pdf" && !f.name.toLowerCase().endsWith(".pdf"))
      return setFileError("Please upload your resume as a PDF.");
    if (f.size > MAX_MB * 1024 * 1024) return setFileError(`Your resume must be under ${MAX_MB} MB.`);
    setFile(f);
  };

  const submit = async (e) => {
    e.preventDefault();
    if (!file) return setFileError("Please attach your resume (PDF).");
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

  if (done) {
    const link = statusLink(done.status_token);
    return (
      <PublicFrame>
        <div className="card public-card">
          <div className="success-mark">✓</div>
          <h1>{done.replaced ? "Application updated" : "Application received"}</h1>
          <p className="muted">
            {done.replaced
              ? `We replaced your earlier application for ${done.job_title} with this one.`
              : `Thanks for applying for ${done.job_title}.`}
          </p>
          <div className="reference">
            Reference <b>{done.reference}</b>
          </div>
          <label>
            Your private status link <small>Bookmark it. Anyone with this link can see your application's progress.</small>
            <div className="copy-row">
              <input readOnly value={link} onFocus={(e) => e.target.select()} />
              <button
                type="button"
                onClick={() => navigator.clipboard?.writeText(link).then(() => setCopied(true))}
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
            Uploaded the wrong file? Apply again with the same email before the team starts reviewing, and the new
            resume replaces the old one.
          </p>
        </div>
      </PublicFrame>
    );
  }

  const live = warningsFor(job, form);
  const musts = job.requirements?.must_have || [];
  const missingMusts = musts.filter((m) => !form.must_haves.includes(m));

  return (
    <PublicFrame>
      <div className="card public-card">
        <div className="eyebrow">{[job.department, job.location].filter(Boolean).join(" · ") || "Open role"}</div>
        <h1>{job.title}</h1>
        {job.description && <p className="job-description">{job.description}</p>}
        {job.required_skills.length > 0 && (
          <div className="chips">
            {job.required_skills.map((s) => (
              <span key={s} className="chip">
                {s}
              </span>
            ))}
          </div>
        )}

        {!job.accepting ? (
          <div className="notice">This role isn't accepting applications right now.</div>
        ) : (
          <form className="apply-form" onSubmit={submit}>
            <div className="form-grid">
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
              <label>
                CGPA <small>(out of 10)</small>
                <input type="number" step="0.01" min="0.01" max="10" value={form.cgpa} onChange={set("cgpa")} />
              </label>
              <label>
                Graduation year
                <input
                  type="number"
                  min="1950"
                  max="2100"
                  value={form.graduation_year}
                  onChange={set("graduation_year")}
                />
              </label>
            </div>

            {musts.length > 0 && (
              <fieldset className="musts">
                <legend>This role asks for — tick what applies to you</legend>
                {musts.map((m) => (
                  <label key={m} className="check">
                    <input type="checkbox" checked={form.must_haves.includes(m)} onChange={() => toggleMust(m)} />
                    {m}
                  </label>
                ))}
                <small className="muted">We'll look for it on your resume too, so make sure it's mentioned there.</small>
              </fieldset>
            )}

            <label className={`dropzone ${file ? "has-file" : ""}`}>
              <input type="file" accept="application/pdf,.pdf" onChange={(e) => pickFile(e.target.files[0])} />
              <span>{file ? `📄 ${file.name}` : "Attach your resume (PDF, up to 5 MB)"}</span>
            </label>
            {fileError && <div className="error">{fileError}</div>}

            {(live.length > 0 || (missingMusts.length > 0 && (form.cgpa || form.graduation_year))) && (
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

            <label className="check consent">
              <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} required />
              <span>
                I agree that this company can store my resume and details to review this application. My resume
                may be read by an AI service to fill in my details and compare it with the role; people make every
                decision.
              </span>
            </label>

            {error && <div className="error">{error}</div>}
            <button disabled={busy || !consent}>{busy ? "Sending…" : "Submit application"}</button>
          </form>
        )}
      </div>
    </PublicFrame>
  );
}

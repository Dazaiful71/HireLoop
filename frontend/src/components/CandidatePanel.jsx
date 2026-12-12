import { useEffect, useState } from "react";
import { api, openResume } from "../api";

const STAGES = ["applied", "screening", "interview", "offer", "hired", "rejected"];

export default function CandidatePanel({ id, version, job, canEdit, isAdmin, onClose, onChange, onDeleted, onMove }) {
  const [cand, setCand] = useState(null);
  const [edit, setEdit] = useState(null);
  const [fb, setFb] = useState({ rating: 4, comment: "" });
  const [error, setError] = useState("");
  const [showText, setShowText] = useState(false);
  const [team, setTeam] = useState([]);
  const [briefLoading, setBriefLoading] = useState(false);
  const [briefError, setBriefError] = useState("");

  const load = () => api.candidate(id).then(setCand).catch((e) => setError(e.message));
  useEffect(() => {
    load();
  }, [id, version]);
  useEffect(() => {
    if (canEdit) api.team().then(setTeam).catch(() => {});
  }, [canEdit]);

  if (!cand) return <aside className="panel">{error || "Loading…"}</aside>;

  const save = async () => {
    try {
      const updated = await api.updateCandidate(id, {
        ...edit,
        skills: edit.skills.split(",").map((s) => s.trim()).filter(Boolean),
        years_experience: edit.years_experience === "" ? null : Number(edit.years_experience),
      });
      onChange(updated);
      setEdit(null);
      load();
    } catch (err) {
      setError(err.message);
    }
  };

  const sendFeedback = async (e) => {
    e.preventDefault();
    try {
      await api.addFeedback(id, { rating: Number(fb.rating), comment: fb.comment });
      setFb({ rating: 4, comment: "" });
      load();
    } catch (err) {
      setError(err.message);
    }
  };

  const toggleInterviewer = async (userId) => {
    const current = cand.interviewers.map((u) => u.id);
    const next = current.includes(userId) ? current.filter((x) => x !== userId) : [...current, userId];
    try {
      onChange(await api.assignInterviewers(id, next));
      load();
    } catch (err) {
      setError(err.message);
    }
  };

  const viewResume = () => openResume(id).catch((err) => setError(err.message));

  const makeBrief = async (refresh) => {
    setBriefLoading(true);
    setBriefError("");
    try {
      const brief = await api.brief(id, refresh);
      setCand((c) => ({ ...c, ai_summary: brief.summary, ai_questions: brief.questions, has_brief: true }));
    } catch (err) {
      setBriefError(err.message);
    } finally {
      setBriefLoading(false);
    }
  };

  const remove = async () => {
    if (!window.confirm(`Delete ${cand.name}? This cannot be undone.`)) return;
    await api.deleteCandidate(id);
    onDeleted(id);
  };

  const missing = job.required_skills.filter((s) => !cand.skills.includes(s));

  return (
    <aside className="panel">
      <button className="ghost close" onClick={onClose}>
        ✕
      </button>
      {edit ? (
        <div className="form-grid single">
          <label>
            Name
            <input value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} />
          </label>
          <label>
            Email
            <input value={edit.email} onChange={(e) => setEdit({ ...edit, email: e.target.value })} />
          </label>
          <label>
            Phone
            <input value={edit.phone} onChange={(e) => setEdit({ ...edit, phone: e.target.value })} />
          </label>
          <label>
            Years of experience
            <input
              type="number"
              step="0.5"
              value={edit.years_experience}
              onChange={(e) => setEdit({ ...edit, years_experience: e.target.value })}
            />
          </label>
          <label>
            Skills
            <input value={edit.skills} onChange={(e) => setEdit({ ...edit, skills: e.target.value })} />
          </label>
          <div className="row">
            <button onClick={save}>Save</button>
            <button className="ghost" onClick={() => setEdit(null)}>
              Cancel
            </button>
          </div>
        </div>
      ) : (
        <>
          <h2>{cand.name}</h2>
          {cand.parse_status === "pending" && <div className="ok">Reading this resume… the card fills in by itself.</div>}
          {cand.parse_status === "failed" && <div className="error">Couldn't read this resume: {cand.parse_error}</div>}
          <div className="muted">
            {cand.email || "no email"} · {cand.phone || "no phone"}
            {cand.source === "email" && " · applied by email"}
          </div>
          <div className="facts">
            <div title="Required skills listed by name">
              <b>{cand.match_score}%</b> match
            </div>
            {cand.semantic_score !== null && cand.semantic_score !== undefined && (
              <div title="Required skills the resume describes, in any words">
                <b>{cand.semantic_score}%</b> AI fit
              </div>
            )}
            <div>
              <b>{cand.years_experience ?? "?"}</b> yrs exp.
            </div>
            <div>
              parsed by <b>{cand.parsed_by === "llm" ? "AI" : "rules"}</b>
            </div>
          </div>
          <div className="chips">
            {cand.skills.map((s) => (
              <span key={s} className={`chip ${job.required_skills.includes(s) ? "hit" : ""}`}>
                {s}
              </span>
            ))}
          </div>
          {missing.length > 0 && <div className="muted small">Missing: {missing.join(", ")}</div>}
          {cand.semantic_matches && cand.semantic_matches.length > 0 && (
            <details className="evidence">
              <summary>Why this AI fit score?</summary>
              <ul>
                {cand.semantic_matches.map((m) => (
                  <li key={m.skill} className={m.matched ? "hit" : "miss"}>
                    <b>
                      {m.matched ? "✓" : "✗"} {m.skill}
                    </b>
                    {m.matched ? (
                      <span> — “{m.evidence}”</span>
                    ) : (
                      <span className="muted"> — nothing close enough on the resume</span>
                    )}
                    {m.similarity < 1 && <span className="muted small"> ({m.similarity.toFixed(2)})</span>}
                  </li>
                ))}
              </ul>
            </details>
          )}
          {cand.stage === "rejected" && cand.rejection_reason && (
            <div className="muted small">Rejected: {cand.rejection_reason}</div>
          )}
          {cand.has_resume_file && (
            <button className="ghost small" onClick={viewResume}>
              Open original resume
            </button>
          )}

          {canEdit && (
            <div className="row">
              <select value={cand.stage} onChange={(e) => onMove(cand, e.target.value).then(load)}>
                {STAGES.map((s) => (
                  <option key={s}>{s}</option>
                ))}
              </select>
              <button
                className="ghost"
                onClick={() =>
                  setEdit({
                    name: cand.name,
                    email: cand.email || "",
                    phone: cand.phone || "",
                    years_experience: cand.years_experience ?? "",
                    skills: cand.skills.join(", "),
                  })
                }
              >
                Fix details
              </button>
              {isAdmin && (
                <button className="ghost danger" onClick={remove}>
                  Delete
                </button>
              )}
            </div>
          )}
        </>
      )}

      {error && <div className="error">{error}</div>}

      {cand.parse_status === "done" && (
        <>
          <h3>AI brief</h3>
          {cand.ai_summary ? (
            <div className="brief">
              <p>{cand.ai_summary}</p>
              <ol>
                {(cand.ai_questions || []).map((q, i) => (
                  <li key={i}>{q}</li>
                ))}
              </ol>
              <button className="ghost small" onClick={() => makeBrief(true)} disabled={briefLoading}>
                {briefLoading ? "Writing…" : "Regenerate"}
              </button>
            </div>
          ) : (
            <button className="ghost small brief-btn" onClick={() => makeBrief(false)} disabled={briefLoading}>
              {briefLoading ? "Writing the brief…" : "Generate summary and interview questions"}
            </button>
          )}
          {briefError && <div className="error">{briefError}</div>}
        </>
      )}

      <h3>Interviewers</h3>
      {canEdit && team.length > 0 ? (
        <div className="interviewer-picks">
          {team.map((u) => (
            <label key={u.id}>
              <input
                type="checkbox"
                checked={cand.interviewers.some((i) => i.id === u.id)}
                onChange={() => toggleInterviewer(u.id)}
              />
              {u.name}
            </label>
          ))}
        </div>
      ) : (
        <div className="muted small">
          {cand.interviewers.length ? cand.interviewers.map((u) => u.name).join(", ") : "Nobody assigned yet."}
        </div>
      )}

      <h3>Feedback</h3>
      <form className="feedback-form" onSubmit={sendFeedback}>
        <select value={fb.rating} onChange={(e) => setFb({ ...fb, rating: e.target.value })}>
          {[5, 4, 3, 2, 1].map((n) => (
            <option key={n} value={n}>
              {"★".repeat(n)}
            </option>
          ))}
        </select>
        <input
          placeholder="What stood out in the interview?"
          value={fb.comment}
          onChange={(e) => setFb({ ...fb, comment: e.target.value })}
        />
        <button>Add</button>
      </form>
      {cand.feedback_hidden > 0 && (
        <div className="hidden-note">
          {cand.feedback_hidden} {cand.feedback_hidden === 1 ? "review is" : "reviews are"} hidden until you
          leave yours, so your rating is your own.
        </div>
      )}
      {cand.feedback.length === 0 && cand.feedback_hidden === 0 && <div className="muted small">No feedback yet.</div>}
      {cand.feedback.map((f) => (
        <div key={f.id} className="feedback">
          <div>
            <span className="stars">{"★".repeat(f.rating)}</span> <b>{f.author_name}</b>
          </div>
          {f.comment && <div>{f.comment}</div>}
        </div>
      ))}

      <button className="ghost small" onClick={() => setShowText(!showText)}>
        {showText ? "Hide" : "Show"} extracted resume text
      </button>
      {showText && <pre className="resume-text">{cand.resume_text}</pre>}
    </aside>
  );
}

import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../App";
import RequirementsFields, { EMPTY_REQUIREMENTS, summarize, toRequirements } from "../components/RequirementsFields";

export default function Jobs() {
  const { user } = useAuth();
  const [jobs, setJobs] = useState([]);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState({ title: "", department: "", location: "", skills: "", description: "", accepting: true });
  const [reqs, setReqs] = useState(EMPTY_REQUIREMENTS);
  const [error, setError] = useState("");

  const load = () => api.jobs().then(setJobs).catch((e) => setError(e.message));
  useEffect(() => {
    load();
  }, []);

  const create = async (e) => {
    e.preventDefault();
    setError("");
    try {
      await api.createJob({
        title: form.title,
        department: form.department,
        location: form.location,
        description: form.description,
        accepting_applications: form.accepting,
        required_skills: form.skills.split(",").map((s) => s.trim()).filter(Boolean),
        requirements: toRequirements(reqs),
      });
      setForm({ title: "", department: "", location: "", skills: "", description: "", accepting: true });
      setReqs(EMPTY_REQUIREMENTS);
      setShowForm(false);
      load();
    } catch (err) {
      setError(err.message);
    }
  };

  const canEdit = user.role !== "interviewer";

  return (
    <section>
      <div className="page-head">
        <h1>Open roles</h1>
        {canEdit && <button onClick={() => setShowForm(!showForm)}>{showForm ? "Cancel" : "+ New job"}</button>}
      </div>

      {showForm && (
        <form className="card form-grid" onSubmit={create}>
          <label>
            Title
            <input value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} required />
          </label>
          <label>
            Department
            <input value={form.department} onChange={(e) => setForm({ ...form, department: e.target.value })} />
          </label>
          <label>
            Location
            <input value={form.location} onChange={(e) => setForm({ ...form, location: e.target.value })} />
          </label>
          <label className="wide">
            Required skills <small>(comma separated, used for the match score)</small>
            <input
              value={form.skills}
              placeholder="python, fastapi, postgresql"
              onChange={(e) => setForm({ ...form, skills: e.target.value })}
            />
          </label>
          <label className="wide">
            Description <small>(shown to candidates on the apply page)</small>
            <textarea
              rows={4}
              maxLength={5000}
              value={form.description}
              onChange={(e) => setForm({ ...form, description: e.target.value })}
            />
          </label>
          <div className="wide section-label">
            Eligibility requirements <small>(optional: candidates who miss one are flagged, never auto-rejected)</small>
          </div>
          <RequirementsFields value={reqs} onChange={setReqs} />
          <label className="wide check">
            <input
              type="checkbox"
              checked={form.accepting}
              onChange={(e) => setForm({ ...form, accepting: e.target.checked })}
            />
            Open a public apply page for this job
          </label>
          <button className="wide">Create job</button>
        </form>
      )}

      {error && <div className="error">{error}</div>}
      {jobs.length === 0 && !showForm && <div className="empty">No jobs yet. Create one to start hiring.</div>}

      <div className="job-grid">
        {jobs.map((j) => (
          <Link key={j.id} to={`/jobs/${j.id}`} className={`card job-card ${j.status}`}>
            <div className="job-title">{j.title}</div>
            <div className="muted">{[j.department, j.location].filter(Boolean).join(" · ") || "—"}</div>
            <div className="chips">
              {j.required_skills.map((s) => (
                <span key={s} className="chip">
                  {s}
                </span>
              ))}
            </div>
            {summarize(j.requirements).length > 0 && (
              <div className="muted small">Requires: {summarize(j.requirements).join(" · ")}</div>
            )}
            <div className="job-foot">
              <span>{j.candidate_count} candidates</span>
              <span className={`status ${j.status}`}>
                {j.status === "open" && j.accepting_applications ? "accepting" : j.status}
              </span>
            </div>
          </Link>
        ))}
      </div>
    </section>
  );
}

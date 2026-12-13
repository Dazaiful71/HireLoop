import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";

/** Candidates you're assigned to interview who are still waiting for your feedback. */
export default function MyInterviews() {
  const [items, setItems] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api.myInterviews().then(setItems).catch((e) => setError(e.message));
  }, []);

  return (
    <section>
      <div className="page-head">
        <div>
          <h1>My interviews</h1>
          <div className="muted">Candidates waiting for your feedback.</div>
        </div>
      </div>
      {error && <div className="error">{error}</div>}
      {items && items.length === 0 && <div className="empty">You're all caught up.</div>}
      {items && items.length > 0 && (
        <div className="job-grid">
          {items.map(({ candidate: c, job_title }) => (
            <Link key={c.id} to={`/jobs/${c.job_id}`} className="card job-card">
              <div className="job-title">{c.name}</div>
              <div className="muted small">{job_title}</div>
              <div className="job-foot">
                <span className="status">{c.stage}</span>
                <span>{c.fit_source === "ai" ? `AI fit ${c.fit_score}%` : `${c.fit_score}% match`}</span>
              </div>
            </Link>
          ))}
        </div>
      )}
    </section>
  );
}

import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api } from "../api";
import { PublicFrame } from "./Apply";

const HINTS = [
  "We have your application. The team hasn't opened it yet.",
  "The team is looking at your application.",
  "You're in the interview stage. The team will contact you directly to schedule.",
  "A decision has been made. The team will contact you by email.",
];

/** Candidate's private status page. Deliberately shows only coarse steps: never notes, scores or reasons. */
export default function Status() {
  const { token } = useParams();
  const [status, setStatus] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api.applicationStatus(token).then(setStatus).catch((e) => setError(e.message));
  }, [token]);

  if (error)
    return (
      <PublicFrame>
        <div className="card public-card">{error}</div>
      </PublicFrame>
    );
  if (!status) return <PublicFrame><div className="muted">Loading…</div></PublicFrame>;

  return (
    <PublicFrame>
      <div className="card public-card">
        <div className="eyebrow">Application {status.reference}</div>
        <h1>{status.job_title}</h1>
        <p className="muted small">Applied {new Date(status.applied_at).toLocaleDateString()}</p>
        <ol className="steps">
          {status.steps.map((label, i) => {
            const n = i + 1;
            const state = n < status.step ? "done" : n === status.step ? "current" : "todo";
            return (
              <li key={label} className={state}>
                <span className="dot">{state === "done" ? "✓" : n}</span>
                {label}
              </li>
            );
          })}
        </ol>
        <p>{HINTS[status.step - 1]}</p>
      </div>
    </PublicFrame>
  );
}

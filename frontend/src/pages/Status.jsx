import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api } from "../api";
import { PublicFrame, StepTrack } from "./Apply";

/** Candidate's private status link. Deliberately coarse: never notes, scores or reasons. */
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
        <div className="card public-card">
          <h2>We couldn't find this application</h2>
          <p className="muted">Check that you copied the whole link from your confirmation screen.</p>
        </div>
      </PublicFrame>
    );
  if (!status)
    return (
      <PublicFrame>
        <div className="muted">Loading…</div>
      </PublicFrame>
    );

  const applied = new Date(status.applied_at).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" });
  return (
    <PublicFrame>
      <div className="card public-card">
        <div className="job-meta">Application {status.reference}</div>
        <h1>{status.job_title}</h1>
        <p className="muted small">Applied on {applied}</p>
        <StepTrack current={status.step} />
      </div>
    </PublicFrame>
  );
}

import { useCallback, useEffect, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { api, REJECTION_REASONS } from "../api";
import { useAuth } from "../App";
import { useBoardSocket } from "../useBoardSocket";
import CandidatePanel from "../components/CandidatePanel";

export const STAGES = ["applied", "screening", "interview", "offer", "hired", "rejected"];
// Names the server uses for events that no team member triggered (see backend/app/ingest.py, tasks.py).
const PARSER = "HireLoop parser";
const EMAIL_INTAKE = "Email intake";

function CardStatus({ c }) {
  if (c.parse_status === "pending") return <div className="muted small">Reading resume…</div>;
  if (c.parse_status === "failed")
    return <div className="small parse-failed">Couldn't read this resume: {c.parse_error}</div>;
  return <div className="muted small">{c.email || "no email found"}</div>;
}

export default function Board() {
  const { jobId } = useParams();
  const { user } = useAuth();
  const [job, setJob] = useState(null);
  const [candidates, setCandidates] = useState([]);
  const [selected, setSelected] = useState(null);
  const [toast, setToast] = useState("");
  const [uploading, setUploading] = useState(0);
  const [error, setError] = useState("");
  const [rejecting, setRejecting] = useState(null); // candidate waiting for a rejection reason
  const [reason, setReason] = useState(REJECTION_REASONS[0]);
  const [panelVersion, setPanelVersion] = useState(0);
  const fileInput = useRef();
  const selectedRef = useRef(null);
  selectedRef.current = selected;
  const canEdit = user.role !== "interviewer";

  useEffect(() => {
    api.job(jobId).then(setJob).catch((e) => setError(e.message));
    api.candidates(jobId).then(setCandidates).catch((e) => setError(e.message));
  }, [jobId]);

  const flash = (msg) => {
    setToast(msg);
    setTimeout(() => setToast(""), 3000);
  };

  const upsert = (c) =>
    setCandidates((list) => {
      const i = list.findIndex((x) => x.id === c.id);
      if (i === -1) return [c, ...list];
      const copy = [...list];
      copy[i] = c;
      return copy;
    });

  const onEvent = useCallback(
    (event) => {
      if (event.candidate) upsert(event.candidate);
      // Keep an open panel current, e.g. when parsing finishes or someone generates the AI brief.
      if (event.candidate && event.candidate.id === selectedRef.current) setPanelVersion((v) => v + 1);
      if (event.type === "candidate_deleted" || event.type === "upload_rejected")
        setCandidates((l) => l.filter((c) => c.id !== event.candidate_id));
      if (event.type === "upload_rejected") {
        // Found to be a duplicate only after background parsing, so the upload itself succeeded.
        setError((prev) => [prev, event.detail].filter(Boolean).join("\n"));
        return;
      }
      if (event.by === PARSER) return; // a card filling in after parsing is visible on its own
      if (event.by && event.by !== user.name) {
        const name = event.candidate?.name || "a candidate";
        const text = {
          candidate_added: event.by === EMAIL_INTAKE ? `New application by email` : `${event.by} added ${name}`,
          candidate_moved: `${event.by} moved ${name} to ${event.candidate?.stage}`,
          candidate_updated: `${event.by} edited ${name}`,
          feedback_added: `${event.by} left feedback`,
          candidate_deleted: `${event.by} removed a candidate`,
        }[event.type];
        if (text) flash(text);
      }
    },
    [user.name],
  );
  const { status, viewers } = useBoardSocket(jobId, onEvent);

  const uploadFiles = async (files) => {
    setError("");
    const problems = []; // keep every failure (e.g. duplicates), not just the last one
    for (const file of files) {
      setUploading((n) => n + 1);
      try {
        upsert(await api.uploadResume(jobId, file));
      } catch (err) {
        problems.push(`${file.name}: ${err.message}`);
        setError(problems.join("\n"));
      } finally {
        setUploading((n) => n - 1);
      }
    }
  };

  const move = async (candidate, stage, why) => {
    if (candidate.stage === stage) return;
    if (stage === "rejected" && !why) {
      setReason(REJECTION_REASONS[0]);
      setRejecting(candidate); // ask why first; the modal calls move again with the reason
      return;
    }
    const previous = candidate.stage;
    upsert({ ...candidate, stage }); // optimistic: card moves instantly
    try {
      upsert(await api.moveStage(candidate.id, stage, why));
    } catch (err) {
      upsert({ ...candidate, stage: previous }); // put it back if the server said no
      setError(err.message);
    }
    setPanelVersion((v) => v + 1);
  };

  if (!job) return <div className="muted">{error || "Loading…"}</div>;

  return (
    <section>
      <div className="page-head">
        <div>
          <h1>{job.title}</h1>
          <div className="muted">
            {[job.department, job.location].filter(Boolean).join(" · ")}
            <span className={`live ${status}`}>
              ● {status === "live" ? `Live · ${viewers} viewing` : status}
            </span>
          </div>
        </div>
        {canEdit && job.status === "open" && (
          <div>
            <input
              ref={fileInput}
              type="file"
              multiple
              accept=".pdf,.png,.jpg,.jpeg,.txt"
              hidden
              onChange={(e) => {
                uploadFiles([...e.target.files]);
                e.target.value = "";
              }}
            />
            <button onClick={() => fileInput.current.click()} disabled={uploading > 0}>
              {uploading ? `Parsing ${uploading}…` : "Upload resumes"}
            </button>
          </div>
        )}
      </div>

      {error && <div className="error multiline">{error}</div>}

      <div className="board">
        {STAGES.map((stage) => {
          const items = candidates.filter((c) => c.stage === stage);
          return (
            <div
              key={stage}
              className={`column ${stage}`}
              onDragOver={(e) => canEdit && e.preventDefault()}
              onDrop={(e) => {
                const id = Number(e.dataTransfer.getData("text/plain"));
                const cand = candidates.find((c) => c.id === id);
                if (cand) move(cand, stage);
              }}
            >
              <div className="column-head">
                {stage} <span>{items.length}</span>
              </div>
              {items.map((c) => (
                <div
                  key={c.id}
                  className="card cand-card"
                  draggable={canEdit}
                  onDragStart={(e) => e.dataTransfer.setData("text/plain", String(c.id))}
                  onClick={() => setSelected(c.id)}
                >
                  <div className="cand-top">
                    <strong>{c.name}</strong>
                    {c.parse_status === "pending" ? (
                      <span className="score pending">…</span>
                    ) : (
                      <span className="scores">
                        <span
                          className={`score s${Math.floor(c.match_score / 34)}`}
                          title="Keyword match: required skills listed by name"
                        >
                          {c.match_score}%
                        </span>
                        {c.semantic_score !== null && c.semantic_score !== undefined && (
                          <span className="score ai" title="AI fit: required skills the resume describes, in any words">
                            AI {c.semantic_score}%
                          </span>
                        )}
                      </span>
                    )}
                  </div>
                  <CardStatus c={c} />
                  {c.source === "email" && <span className="badge email">via email</span>}
                  {c.interviewers.length > 0 && (
                    <div className="muted small">
                      Interviewers: {c.interviewers.map((u) => u.name).join(", ")}
                    </div>
                  )}
                  {c.interviewers.some((u) => u.id === user.id) &&
                    !c.feedback_author_ids.includes(user.id) &&
                    !["hired", "rejected"].includes(c.stage) && <span className="badge">Your feedback needed</span>}
                  <div className="chips">
                    {c.skills.slice(0, 4).map((s) => (
                      <span key={s} className="chip">
                        {s}
                      </span>
                    ))}
                    {c.skills.length > 4 && <span className="chip">+{c.skills.length - 4}</span>}
                  </div>
                </div>
              ))}
              {items.length === 0 && <div className="drop-hint">Drop here</div>}
            </div>
          );
        })}
      </div>

      {selected && (
        <CandidatePanel
          id={selected}
          version={panelVersion}
          job={job}
          canEdit={canEdit}
          isAdmin={user.role === "admin"}
          onClose={() => setSelected(null)}
          onChange={upsert}
          onDeleted={(id) => {
            setCandidates((l) => l.filter((c) => c.id !== id));
            setSelected(null);
          }}
          onMove={move}
        />
      )}
      {rejecting && (
        <div className="modal-backdrop" onClick={() => setRejecting(null)}>
          <form
            className="card modal"
            onClick={(e) => e.stopPropagation()}
            onSubmit={(e) => {
              e.preventDefault();
              const cand = rejecting;
              setRejecting(null);
              move(cand, "rejected", reason);
            }}
          >
            <h2>Reject {rejecting.name}</h2>
            <label>
              Main reason
              <small>Shows up in Analytics, so you can see why candidates are lost.</small>
              <select value={reason} onChange={(e) => setReason(e.target.value)} autoFocus>
                {REJECTION_REASONS.map((r) => (
                  <option key={r}>{r}</option>
                ))}
              </select>
            </label>
            <div className="row">
              <button>Reject</button>
              <button type="button" className="ghost" onClick={() => setRejecting(null)}>
                Cancel
              </button>
            </div>
          </form>
        </div>
      )}
      {toast && <div className="toast">{toast}</div>}
    </section>
  );
}

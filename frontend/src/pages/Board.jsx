import { useCallback, useEffect, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { api, applyLink, REJECTION_REASONS } from "../api";
import { useAuth } from "../App";
import { useBoardSocket } from "../useBoardSocket";
import CandidatePanel from "../components/CandidatePanel";
import ImportModal from "../components/ImportModal";
import RequirementsFields, { fromRequirements, summarize, toRequirements } from "../components/RequirementsFields";

export const STAGES = ["applied", "screening", "interview", "offer", "hired", "rejected"];
// Names the server uses for events that no team member triggered (see backend/app/ingest.py, tasks.py).
const PARSER = "HireLoop parser";
const EMAIL_INTAKE = "Email intake";
const APPLY_PAGE = "Apply page";
// Short card labels for alerts from backend/app/alerts.py; the full message is the tooltip.
const ALERT_LABEL = {
  cgpa_mismatch: "CGPA mismatch",
  graduation_year_mismatch: "Grad year mismatch",
  instructions_in_resume: "Hidden instructions",
  resume_download_failed: "Resume link failed",
  no_resume: "No resume",
  ai_fit_unavailable: "AI fit failed",
};

const SOURCE_BADGE = { email: "via email", portal: "applied online", import: "imported" };

/** Same order as rank_key in backend/app/routers/candidates.py, so live updates land in the right place:
 *  scored cards first, then ones whose AI fit failed (retry pending), then ones still being read;
 *  within a group, best fit first. */
function rankKey(c) {
  const group =
    c.parse_status !== "done" ? 2 : (c.alerts || []).some((a) => a.code === "ai_fit_unavailable") ? 1 : 0;
  return [group, -(c.fit_score ?? c.match_score), -c.match_score, new Date(c.created_at).getTime()];
}
function byRank(a, b) {
  const ka = rankKey(a);
  const kb = rankKey(b);
  for (let i = 0; i < ka.length; i++) if (ka[i] !== kb[i]) return ka[i] - kb[i];
  return 0;
}

const resumes = (n) => (n === 1 ? "1 resume is" : `${n} resumes are`);

function minutesSince(iso) {
  return (Date.now() - new Date(iso).getTime()) / 60000;
}

const ELIGIBILITY = {
  eligible: { label: "Eligible", cls: "elig-ok" },
  needs_review: { label: "Check eligibility", cls: "elig-review" },
  not_eligible: { label: "Not eligible", cls: "elig-no" },
};

function EligibilityBadge({ c }) {
  const e = c.eligibility;
  if (!e || e.status === "none" || c.parse_status !== "done") return null;
  const { label, cls } = ELIGIBILITY[e.status];
  const why = e.checks
    .filter((x) => x.result !== "pass")
    .map((x) => `${x.requirement}: ${x.detail}`)
    .join("\n");
  return (
    <span className={`badge ${cls}`} title={why || "Meets every requirement"}>
      {label}
    </span>
  );
}

function CardStatus({ c, stuckAfter }) {
  if (c.parse_status === "pending")
    return stuckAfter && minutesSince(c.created_at) > stuckAfter ? (
      <div className="small stuck" title="Is the background worker running? See the banner at the top.">
        Still waiting for a worker…
      </div>
    ) : (
      <div className="muted small">Reading resume…</div>
    );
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
  const [filter, setFilter] = useState("all"); // eligibility filter
  const [editingReqs, setEditingReqs] = useState(null); // requirements form while editing
  const [editingJob, setEditingJob] = useState(null); // apply-page details while editing
  const [importing, setImporting] = useState(false);
  const [health, setHealth] = useState(null);
  const [, setTick] = useState(0); // re-render each minute so "still waiting" notices appear on time
  const fileInput = useRef();
  const selectedRef = useRef(null);
  selectedRef.current = selected;
  const canEdit = user.role !== "interviewer";

  const reload = useCallback(() => {
    api.job(jobId).then(setJob).catch((e) => setError(e.message));
    api.candidates(jobId).then(setCandidates).catch((e) => setError(e.message));
  }, [jobId]);
  useEffect(() => {
    reload();
  }, [reload]);

  // Uploads wait in the queue if no worker is running; check so we can say so instead of spinning forever.
  useEffect(() => {
    const check = () => api.health().then(setHealth).catch(() => {});
    check();
    const timer = setInterval(() => {
      check();
      setTick((t) => t + 1);
    }, 60000);
    return () => clearInterval(timer);
  }, []);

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
      if (event.type === "job_updated") api.job(jobId).then(setJob).catch(() => {});
      if (event.type === "requirements_changed") {
        reload(); // every card's eligibility may have changed
        setPanelVersion((v) => v + 1);
      }
      if (event.by === PARSER) return; // a card filling in after parsing is visible on its own
      if (event.by && event.by !== user.name) {
        const name = event.candidate?.name || "a candidate";
        const text = {
          candidate_added:
            event.by === EMAIL_INTAKE
              ? "New application by email"
              : event.by === APPLY_PAGE
                ? `${name} applied online`
                : `${event.by} added ${name}`,
          candidate_moved: `${event.by} moved ${name} to ${event.candidate?.stage}`,
          candidate_updated: `${event.by} edited ${name}`,
          feedback_added: `${event.by} left feedback`,
          candidate_deleted: `${event.by} removed a candidate`,
          requirements_changed: `${event.by} changed the requirements`,
          job_updated: `${event.by} edited the job`,
        }[event.type];
        if (text) flash(text);
      }
    },
    [user.name, reload, jobId],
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

  const saveRequirements = async (e) => {
    e.preventDefault();
    try {
      setJob(await api.setRequirements(jobId, toRequirements(editingReqs)));
      setEditingReqs(null);
      setCandidates(await api.candidates(jobId));
      setPanelVersion((v) => v + 1);
    } catch (err) {
      setError(err.message);
    }
  };

  const saveJob = async (e) => {
    e.preventDefault();
    try {
      setJob(await api.updateJob(jobId, editingJob));
      setEditingJob(null);
    } catch (err) {
      setError(err.message);
    }
  };

  const toggleAccepting = async () => {
    try {
      setJob(await api.updateJob(jobId, { accepting_applications: !job.accepting_applications }));
    } catch (err) {
      setError(err.message);
    }
  };

  const copyApplyLink = () =>
    navigator.clipboard
      ?.writeText(applyLink(jobId))
      .then(() => flash("Apply link copied"))
      .catch(() => flash(applyLink(jobId)));

  if (!job) return <div className="muted">{error || "Loading…"}</div>;

  const hasRequirements = summarize(job.requirements).length > 0;
  const shown = candidates
    .filter((c) => {
      if (filter === "all") return true;
      if (filter === "attention") return (c.alerts || []).length > 0;
      return !hasRequirements || c.eligibility?.status === filter;
    })
    .sort(byRank);
  const stuckAfter = health?.background_parsing ? health.worker_stuck_minutes : null;
  const pendingCount = candidates.filter((c) => c.parse_status === "pending").length;
  const noWorker = health?.queue && (health.queue.error || health.queue.workers === 0);
  const attentionCount = candidates.filter((c) => (c.alerts || []).length > 0).length;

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
          <div className="head-actions">
            <button className="ghost" onClick={copyApplyLink} disabled={!job.accepting_applications}>
              Copy apply link
            </button>
            <button className="ghost" onClick={() => setImporting(true)}>
              Import sheet
            </button>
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

      {canEdit && job.status === "open" && (
        <div className="apply-bar">
          <label className="switch">
            <input type="checkbox" checked={job.accepting_applications} onChange={toggleAccepting} />
            <span>{job.accepting_applications ? "Apply page is open" : "Apply page is closed"}</span>
          </label>
          {job.accepting_applications && (
            <a className="muted small" href={applyLink(jobId)} target="_blank" rel="noreferrer">
              {applyLink(jobId)}
            </a>
          )}
          <button
            className="ghost small inline"
            onClick={() =>
              setEditingJob({
                title: job.title,
                department: job.department,
                location: job.location,
                description: job.description || "",
              })
            }
          >
            Edit job details
          </button>
        </div>
      )}

      {noWorker && pendingCount > 0 && (
        <div className="notice banner">
          {health.queue.error
            ? `The queue is unreachable (${health.queue.error}), so ${pendingCount === 1 ? "1 resume" : `${pendingCount} resumes`} can't be read yet.`
            : `No background worker is running, so ${resumes(pendingCount)} waiting to be read. Start one with: rq worker parsing`}
        </div>
      )}

      <div className="requirements-bar">
        {hasRequirements ? (
          <>
            <span className="muted small">Requirements:</span>
            {summarize(job.requirements).map((r) => (
              <span key={r} className="chip">
                {r}
              </span>
            ))}
            <select className="filter" value={filter} onChange={(e) => setFilter(e.target.value)}>
              <option value="all">All candidates</option>
              <option value="eligible">Eligible</option>
              <option value="needs_review">Check eligibility</option>
              <option value="not_eligible">Not eligible</option>
              <option value="attention">Needs a look ({attentionCount})</option>
            </select>
          </>
        ) : (
          <>
            <span className="muted small">No eligibility requirements.</span>
            {attentionCount > 0 && (
              <select className="filter" value={filter} onChange={(e) => setFilter(e.target.value)}>
                <option value="all">All candidates</option>
                <option value="attention">Needs a look ({attentionCount})</option>
              </select>
            )}
          </>
        )}
        {canEdit && (
          <button className="ghost small inline" onClick={() => setEditingReqs(fromRequirements(job.requirements))}>
            {hasRequirements ? "Edit requirements" : "Add requirements"}
          </button>
        )}
      </div>

      {error && <div className="error multiline">{error}</div>}

      <div className="board">
        {STAGES.map((stage) => {
          const items = shown.filter((c) => c.stage === stage);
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
                      <span
                        className={`score s${Math.floor(c.fit_score / 34)} ${c.fit_source === "ai" ? "ai-ranked" : ""}`}
                        title={
                          c.fit_source === "ai"
                            ? `AI fit: required skills the resume describes, in any words (keyword match ${c.match_score}%)`
                            : "Keyword match: required skills listed by name"
                        }
                      >
                        {c.fit_source === "ai" ? "AI " : ""}
                        {c.fit_score}%
                      </span>
                    )}
                  </div>
                  {c.parse_status === "done" && (
                    <div className={`fit-bar ${c.fit_source}`} aria-hidden="true">
                      <span style={{ width: `${c.fit_score}%` }} />
                    </div>
                  )}
                  <CardStatus c={c} stuckAfter={stuckAfter} />
                  <div className="badges">
                    <EligibilityBadge c={c} />
                    {SOURCE_BADGE[c.source] && <span className="badge source">{SOURCE_BADGE[c.source]}</span>}
                    {(c.alerts || []).map((a) => (
                      <span key={a.code} className="badge alert" title={a.message}>
                        ⚠ {ALERT_LABEL[a.code] || a.code}
                      </span>
                    ))}
                  </div>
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
      {importing && <ImportModal jobId={jobId} onClose={() => setImporting(false)} onImported={reload} />}
      {editingJob && (
        <div className="modal-backdrop" onClick={() => setEditingJob(null)}>
          <form className="card modal wide-modal" onClick={(e) => e.stopPropagation()} onSubmit={saveJob}>
            <h2>Job details</h2>
            <small className="muted">Shown to candidates on the apply page.</small>
            <label>
              Title
              <input value={editingJob.title} onChange={(e) => setEditingJob({ ...editingJob, title: e.target.value })} required />
            </label>
            <div className="form-grid">
              <label>
                Department
                <input
                  value={editingJob.department}
                  onChange={(e) => setEditingJob({ ...editingJob, department: e.target.value })}
                />
              </label>
              <label>
                Location
                <input
                  value={editingJob.location}
                  onChange={(e) => setEditingJob({ ...editingJob, location: e.target.value })}
                />
              </label>
            </div>
            <label>
              Description
              <textarea
                rows={7}
                maxLength={5000}
                value={editingJob.description}
                onChange={(e) => setEditingJob({ ...editingJob, description: e.target.value })}
              />
            </label>
            <div className="row">
              <button>Save</button>
              <button type="button" className="ghost" onClick={() => setEditingJob(null)}>
                Cancel
              </button>
            </div>
          </form>
        </div>
      )}
      {editingReqs && (
        <div className="modal-backdrop" onClick={() => setEditingReqs(null)}>
          <form className="card modal" onClick={(e) => e.stopPropagation()} onSubmit={saveRequirements}>
            <h2>Eligibility requirements</h2>
            <small className="muted">
              Candidates who clearly miss one are flagged "Not eligible"; missing information shows as "Check
              eligibility". Nobody is rejected automatically. Leave a field empty for no requirement.
            </small>
            <RequirementsFields value={editingReqs} onChange={setEditingReqs} />
            <div className="row">
              <button>Save</button>
              <button type="button" className="ghost" onClick={() => setEditingReqs(null)}>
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

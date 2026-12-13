import { useState } from "react";
import { api } from "../api";

const FIELD_LABELS = {
  name: "Name",
  email: "Email (required)",
  phone: "Phone",
  cgpa: "CGPA",
  graduation_year: "Graduation year",
  resume_link: "Resume link (Google Drive)",
  skills: "Skills",
};

const STATUS_LABEL = { ready: "Ready", duplicate: "Duplicate", skip: "Skipped" };

/**
 * Import applicants from a Google Form's response sheet (File → Download → CSV).
 * Step 1: pick the CSV, step 2: check the column mapping and the problems we found, step 3: import.
 */
export default function ImportModal({ jobId, onClose, onImported }) {
  const [csv, setCsv] = useState(null);
  const [zip, setZip] = useState(null);
  const [preview, setPreview] = useState(null);
  const [mapping, setMapping] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState(null);

  const runPreview = async (file, map) => {
    setBusy(true);
    setError("");
    try {
      const p = await api.previewImport(jobId, file, map);
      setPreview(p);
      setMapping(p.mapping);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const changeMapping = (field, header) => {
    const next = { ...mapping, [field]: header || null };
    setMapping(next);
    runPreview(csv, next);
  };

  const doImport = async () => {
    setBusy(true);
    setError("");
    try {
      const r = await api.runImport(jobId, csv, mapping, zip);
      setResult(r);
      onImported?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const s = preview?.summary;
  const problems = preview?.rows.filter((r) => r.status !== "ready" || r.problems.length > 0) || [];

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="card modal wide-modal" onClick={(e) => e.stopPropagation()}>
        <h2>Import from a spreadsheet</h2>

        {result ? (
          <>
            <div className="ok">
              Imported {result.imported} {result.imported === 1 ? "applicant" : "applicants"}.
              {result.queued && " Resumes are being downloaded and read in the background; cards fill in by themselves."}
            </div>
            {result.skipped.length > 0 && (
              <div className="notice">
                <b>Skipped {result.skipped.length}</b>
                <ul>
                  {result.skipped.slice(0, 20).map((x) => (
                    <li key={x.row}>
                      Row {x.row}: {x.reason}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <div className="row">
              <button onClick={onClose}>Done</button>
            </div>
          </>
        ) : !preview ? (
          <>
            <p className="muted small">
              Using a Google Form? Open its response sheet, choose File → Download → CSV, and pick that file here. We'll
              show what will be imported before anything is added. Resume links must be Google Drive files shared as
              "Anyone with the link".
            </p>
            <label className="dropzone">
              <input
                type="file"
                accept=".csv,text/csv"
                onChange={(e) => {
                  const f = e.target.files[0];
                  if (f) {
                    setCsv(f);
                    runPreview(f, null);
                  }
                }}
              />
              <span>{busy ? "Reading…" : "Choose a CSV file"}</span>
            </label>
          </>
        ) : (
          <>
            <div className="import-summary">
              <span>
                <b>{s.ready}</b> ready
              </span>
              <span>
                <b>{s.duplicates}</b> duplicates
              </span>
              <span>
                <b>{s.skipped}</b> skipped
              </span>
              <span>
                <b>{s.with_resume_link}</b> with a resume link
              </span>
              <span className="muted">of {preview.total_rows} rows</span>
            </div>

            <div className="section-label">Columns</div>
            <div className="mapping-grid">
              {Object.keys(FIELD_LABELS).map((field) => (
                <label key={field}>
                  {FIELD_LABELS[field]}
                  <select value={mapping[field] || ""} onChange={(e) => changeMapping(field, e.target.value)}>
                    <option value="">— not in the sheet —</option>
                    {preview.headers.map((h) => (
                      <option key={h} value={h}>
                        {h}
                      </option>
                    ))}
                  </select>
                </label>
              ))}
            </div>

            {problems.length > 0 && (
              <>
                <div className="section-label">Rows to check</div>
                <div className="import-rows">
                  {problems.map((r) => (
                    <div key={r.row} className={`import-row ${r.status}`}>
                      <span className="muted">Row {r.row}</span>
                      <span>{r.name || r.email || "—"}</span>
                      <span className="badge">{STATUS_LABEL[r.status]}</span>
                      <span className="small">{r.problems.join("; ")}</span>
                    </div>
                  ))}
                </div>
              </>
            )}

            <label>
              Resumes as a ZIP <small>(optional: for rows without a Drive link, matched by email or name in the file name)</small>
              <input type="file" accept=".zip,application/zip" onChange={(e) => setZip(e.target.files[0] || null)} />
            </label>

            <div className="row">
              <button onClick={doImport} disabled={busy || !mapping.email || s.ready === 0}>
                {busy ? "Working…" : `Import ${s.ready} ${s.ready === 1 ? "applicant" : "applicants"}`}
              </button>
              <button className="ghost" onClick={onClose}>
                Cancel
              </button>
            </div>
          </>
        )}
        {error && <div className="error">{error}</div>}
      </div>
    </div>
  );
}

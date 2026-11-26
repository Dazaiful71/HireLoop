import { useEffect, useState } from "react";
import { api } from "../api";

function Funnel({ rows }) {
  const top = Math.max(1, ...rows.map((r) => r.count));
  return (
    <div className="funnel">
      {rows.map((r, i) => {
        const prev = i > 0 ? rows[i - 1].count : null;
        const rate = prev ? Math.round((100 * r.count) / prev) : null;
        return (
          <div key={r.stage} className="funnel-row">
            <span className="funnel-label">{r.stage}</span>
            <div className="funnel-track">
              <div className="funnel-bar" style={{ width: `${(100 * r.count) / top}%` }}>
                {r.count}
              </div>
            </div>
            <span className="muted small">{rate !== null ? `${rate}% from prev.` : ""}</span>
          </div>
        );
      })}
    </div>
  );
}

export default function Analytics() {
  const [overview, setOverview] = useState(null);
  const [jobs, setJobs] = useState([]);
  const [jobId, setJobId] = useState("");
  const [stats, setStats] = useState(null);

  useEffect(() => {
    api.overview().then(setOverview);
    api.jobs().then((list) => {
      setJobs(list);
      if (list.length) setJobId(String(list[0].id));
    });
  }, []);

  useEffect(() => {
    if (jobId) api.jobAnalytics(jobId).then(setStats);
  }, [jobId]);

  return (
    <section>
      <div className="page-head">
        <h1>Analytics</h1>
      </div>
      {overview && (
        <div className="kpis">
          <div className="card kpi">
            <b>{overview.open_jobs}</b>open jobs
          </div>
          <div className="card kpi">
            <b>{overview.total_candidates}</b>candidates
          </div>
          <div className="card kpi">
            <b>{overview.in_interview}</b>in interview
          </div>
          <div className="card kpi">
            <b>{overview.hired}</b>hired
          </div>
        </div>
      )}

      {jobs.length > 0 && (
        <div className="card">
          <div className="row spread">
            <h2>Hiring funnel</h2>
            <select value={jobId} onChange={(e) => setJobId(e.target.value)}>
              {jobs.map((j) => (
                <option key={j.id} value={j.id}>
                  {j.title}
                </option>
              ))}
            </select>
          </div>
          {stats && (
            <>
              <Funnel rows={stats.funnel} />
              <div className="kpis small-kpis">
                <div className="kpi">
                  <b>{stats.conversion_rate}%</b>applied → hired
                </div>
                <div className="kpi">
                  <b>{stats.avg_days_to_hire ?? "—"}</b>avg. days to hire
                </div>
                <div className="kpi">
                  <b>{stats.current_by_stage.rejected}</b>rejected
                </div>
              </div>
              {Object.keys(stats.avg_days_in_stage).length > 0 && (
                <>
                  <h3>Average days in each stage</h3>
                  <div className="chips">
                    {Object.entries(stats.avg_days_in_stage).map(([s, d]) => (
                      <span key={s} className="chip">
                        {s}: {d}d
                      </span>
                    ))}
                  </div>
                </>
              )}
            </>
          )}
        </div>
      )}
    </section>
  );
}

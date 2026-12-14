import { useEffect, useState } from "react";
import { api, DEMO_GUIDE_URL } from "../api";
import { useAuth } from "../App";

const DEMO_ROLES = [
  {
    role: "recruiter",
    title: "Recruiter",
    does: "Run hiring: jobs, the live board, ranking, alerts, imports, moving candidates.",
  },
  {
    role: "interviewer",
    title: "Interviewer",
    does: "See the candidates you're interviewing and leave blind feedback.",
  },
  {
    role: "admin",
    title: "Admin",
    does: "Everything a recruiter can do, plus managing the team and roles.",
  },
];

function DemoWelcome() {
  const { demo, demoLogin } = useAuth();
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  const go = async (role) => {
    setBusy(role);
    setError("");
    try {
      await demoLogin(role);
    } catch (err) {
      setError(err.message);
      setBusy("");
    }
  };

  return (
    <div className="demo-welcome">
      <div className="brand big">
        <span className="brand-mark">H</span>
        <span>
          Hire<span className="brand-accent">Loop</span>
        </span>
      </div>
      <h1 className="demo-title">Campus hiring, from application to offer.</h1>
      <p className="muted demo-lede">
        This is a live demo with sample jobs and candidates. Pick who you want to be; no sign-up needed. Everything
        resets daily, so click anything.
      </p>

      <div className="demo-roles">
        {DEMO_ROLES.map(({ role, title, does }) => (
          <button key={role} className="demo-role" onClick={() => go(role)} disabled={!!busy}>
            <span className="demo-role-title">{busy === role ? "Signing in…" : title}</span>
            <span className="demo-role-who">as {demo.roles[role]}</span>
            <span className="demo-role-does">{does}</span>
          </button>
        ))}
        {demo.apply_job_id && (
          <a className="demo-role candidate" href={`/apply/${demo.apply_job_id}`}>
            <span className="demo-role-title">Candidate</span>
            <span className="demo-role-who">no account</span>
            <span className="demo-role-does">Apply for an open role from the public job page, then track it.</span>
          </a>
        )}
      </div>
      {error && <div className="error">{error}</div>}
      <p className="small muted">
        New here? Follow the{" "}
        <a href={DEMO_GUIDE_URL} target="_blank" rel="noreferrer">
          guided tour
        </a>{" "}
        to see every feature in order.
      </p>
    </div>
  );
}

export default function Login() {
  const { login, demo } = useAuth();
  const [needsSetup, setNeedsSetup] = useState(false);
  const [form, setForm] = useState({ name: "", email: "", password: "" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.setupStatus().then((s) => setNeedsSetup(s.needs_setup)).catch(() => {});
  }, []);

  if (demo?.enabled)
    return (
      <div className="auth-page">
        <DemoWelcome />
      </div>
    );

  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });

  const submit = async (e) => {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      if (needsSetup) await api.register(form);
      await login(form.email, form.password);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth-page">
      <form className="card auth-card" onSubmit={submit}>
        <div className="brand big">
          <span className="brand-mark">H</span>
          <span>
            Hire<span className="brand-accent">Loop</span>
          </span>
        </div>
        <p className="muted">
          {needsSetup ? "Create the admin account for your workspace." : "Sign in to your hiring workspace."}
        </p>
        {needsSetup && (
          <label>
            Name
            <input value={form.name} onChange={set("name")} required />
          </label>
        )}
        <label>
          Email
          <input type="email" value={form.email} onChange={set("email")} required autoFocus />
        </label>
        <label>
          Password
          <input type="password" value={form.password} onChange={set("password")} minLength={8} required />
        </label>
        {error && <div className="error">{error}</div>}
        <button disabled={busy}>{busy ? "Please wait…" : needsSetup ? "Create workspace" : "Sign in"}</button>
      </form>
    </div>
  );
}

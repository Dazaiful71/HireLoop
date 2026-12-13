import { useEffect, useState } from "react";
import { api } from "../api";
import { useAuth } from "../App";

export default function Login() {
  const { login } = useAuth();
  const [needsSetup, setNeedsSetup] = useState(false);
  const [form, setForm] = useState({ name: "", email: "", password: "" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.setupStatus().then((s) => setNeedsSetup(s.needs_setup)).catch(() => {});
  }, []);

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

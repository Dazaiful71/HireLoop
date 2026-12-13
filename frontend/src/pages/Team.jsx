import { useEffect, useState } from "react";
import { api } from "../api";
import { useAuth } from "../App";

export default function Team() {
  const { user: me } = useAuth();
  const [users, setUsers] = useState([]);
  const [form, setForm] = useState({ name: "", email: "", password: "", role: "recruiter" });
  const [msg, setMsg] = useState("");
  const [error, setError] = useState("");

  const load = () => api.users().then(setUsers);
  useEffect(() => {
    load();
  }, []);

  const invite = async (e) => {
    e.preventDefault();
    setError("");
    setMsg("");
    try {
      await api.inviteUser(form);
      setMsg(`${form.name} can now sign in as ${form.role}.`);
      setForm({ name: "", email: "", password: "", role: "recruiter" });
      load();
    } catch (err) {
      setError(err.message);
    }
  };

  const update = async (u, body, done) => {
    setError("");
    setMsg("");
    try {
      await api.updateUser(u.id, body);
      setMsg(done);
      load();
    } catch (err) {
      setError(err.message);
    }
  };

  const toggleActive = (u) => {
    if (u.active && !window.confirm(`Deactivate ${u.name}? They lose access immediately.`)) return;
    update(u, { active: !u.active }, `${u.name} was ${u.active ? "deactivated" : "reactivated"}.`);
  };

  return (
    <section>
      <div className="page-head">
        <h1>Team</h1>
      </div>
      <form className="card form-grid invite-form" onSubmit={invite}>
        <label>
          Name
          <input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
        </label>
        <label>
          Email
          <input type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} required />
        </label>
        <label>
          Temporary password
          <input
            type="password"
            minLength={8}
            value={form.password}
            onChange={(e) => setForm({ ...form, password: e.target.value })}
            required
          />
        </label>
        <label>
          Role
          <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
            <option value="recruiter">Recruiter</option>
            <option value="interviewer">Interviewer</option>
            <option value="admin">Admin</option>
          </select>
          <small>
            {{ recruiter: "Manages jobs and candidates.", interviewer: "Sees candidates and leaves feedback.", admin: "Everything, plus the team." }[form.role]}
          </small>
        </label>
        <div className="wide form-actions">
          <button>Add teammate</button>
        </div>
        {msg && <div className="ok wide">{msg}</div>}
        {error && <div className="error wide">{error}</div>}
      </form>
      <div className="card">
        {users.map((u) => (
          <div key={u.id} className={`team-row ${u.active ? "" : "inactive"}`}>
            <b>
              {u.name} {!u.active && <span className="muted small">(deactivated)</span>}
            </b>
            <span className="muted">{u.email}</span>
            {u.id === me.id ? (
              <span className={`status ${u.role}`}>{u.role} (you)</span>
            ) : (
              <select
                value={u.role}
                onChange={(e) => update(u, { role: e.target.value }, `${u.name} is now ${e.target.value}.`)}
              >
                <option value="recruiter">recruiter</option>
                <option value="interviewer">interviewer</option>
                <option value="admin">admin</option>
              </select>
            )}
            {u.id !== me.id ? (
              <button className={`ghost small ${u.active ? "danger" : ""}`} onClick={() => toggleActive(u)}>
                {u.active ? "Deactivate" : "Reactivate"}
              </button>
            ) : (
              <span />
            )}
          </div>
        ))}
      </div>
    </section>
  );
}

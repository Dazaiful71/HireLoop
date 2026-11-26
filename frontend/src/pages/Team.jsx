import { useEffect, useState } from "react";
import { api } from "../api";

export default function Team() {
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

  return (
    <section>
      <div className="page-head">
        <h1>Team</h1>
      </div>
      <form className="card form-grid" onSubmit={invite}>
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
            <option value="recruiter">recruiter: manage jobs and candidates</option>
            <option value="interviewer">interviewer: view and give feedback</option>
            <option value="admin">admin: everything + team</option>
          </select>
        </label>
        <button className="wide">Add teammate</button>
        {msg && <div className="ok wide">{msg}</div>}
        {error && <div className="error wide">{error}</div>}
      </form>
      <div className="card">
        {users.map((u) => (
          <div key={u.id} className="team-row">
            <b>{u.name}</b>
            <span className="muted">{u.email}</span>
            <span className={`status ${u.role}`}>{u.role}</span>
          </div>
        ))}
      </div>
    </section>
  );
}

import { createContext, useContext, useEffect, useState } from "react";
import { Navigate, NavLink, Link, Route, Routes, useNavigate } from "react-router-dom";
import { api, DEMO_GUIDE_URL, setSignedOutHandler } from "./api";
import Login from "./pages/Login";
import Jobs from "./pages/Jobs";
import Board from "./pages/Board";
import Analytics from "./pages/Analytics";
import Team from "./pages/Team";
import MyInterviews from "./pages/MyInterviews";
import Apply from "./pages/Apply";
import Status from "./pages/Status";

const AuthContext = createContext(null);
export const useAuth = () => useContext(AuthContext);

const ROLE_LABEL = { admin: "Admin", recruiter: "Recruiter", interviewer: "Interviewer" };

/** Shown on every page of the public demo: who you are, switch roles, try the candidate side. */
function DemoBar() {
  const { user, demo, demoLogin } = useAuth();
  if (!demo?.enabled) return null;
  return (
    <div className="demo-bar">
      <span>
        <b>Demo</b> · you're the {ROLE_LABEL[user.role]?.toLowerCase()}. Everything resets daily, so click anything.
      </span>
      <span className="demo-bar-actions">
        Switch to
        {Object.keys(demo.roles)
          .filter((r) => r !== user.role)
          .map((r) => (
            <button key={r} className="link-button" onClick={() => demoLogin(r)}>
              {ROLE_LABEL[r]}
            </button>
          ))}
        {demo.apply_job_id && (
          <a href={`/apply/${demo.apply_job_id}`} target="_blank" rel="noreferrer">
            Candidate view
          </a>
        )}
        <a href={DEMO_GUIDE_URL} target="_blank" rel="noreferrer">
          Guide
        </a>
      </span>
    </div>
  );
}

function Shell({ children }) {
  const { user, logout } = useAuth();
  const initials = user.name
    .split(" ")
    .map((w) => w[0])
    .slice(0, 2)
    .join("")
    .toUpperCase();
  return (
    <div className="shell">
      <header className="topbar">
        <Link to="/" className="brand">
          <span className="brand-mark">H</span>
          <span>
            Hire<span className="brand-accent">Loop</span>
          </span>
        </Link>
        <nav>
          <NavLink to="/" end>
            Jobs
          </NavLink>
          <NavLink to="/interviews">My interviews</NavLink>
          <NavLink to="/analytics">Analytics</NavLink>
          {user.role === "admin" && <NavLink to="/team">Team</NavLink>}
        </nav>
        <div className="who">
          <span className="avatar" title={user.email}>
            {initials}
          </span>
          <span className="who-name">
            {user.name} <em>{user.role}</em>
          </span>
          <button className="ghost" onClick={logout}>
            Log out
          </button>
        </div>
      </header>
      <DemoBar />
      <main>{children}</main>
    </div>
  );
}

export default function App() {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);
  const [demo, setDemo] = useState(null);
  const navigate = useNavigate();

  useEffect(() => {
    api.demoInfo().then(setDemo).catch(() => setDemo({ enabled: false }));
  }, []);

  // The session is an httpOnly cookie we can't read, so ask the server who we are.
  useEffect(() => {
    api
      .me()
      .then(setUser)
      .catch(() => setUser(null))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    setSignedOutHandler(() => {
      setUser(null);
      navigate("/login");
    });
  }, [navigate]);

  const login = async (email, password) => {
    await api.login(email, password); // sets the cookie
    setUser(await api.me());
    navigate("/");
  };
  const demoLogin = async (role) => {
    await api.demoLogin(role); // sets the cookie
    setUser(await api.me());
    navigate("/");
  };
  const logout = async () => {
    await api.logout().catch(() => {});
    setUser(null);
    navigate("/login");
  };

  if (loading) return <div className="center muted">Loading…</div>;

  return (
    <AuthContext.Provider value={{ user, login, logout, demo, demoLogin }}>
      <Routes>
        {/* Candidate-facing pages: no account needed. */}
        <Route path="/apply/:jobId" element={<Apply />} />
        <Route path="/status/:token" element={<Status />} />
        {/* Stable links for the demo guide: job and token ids change on every reset. */}
        <Route
          path="/try/apply"
          element={demo?.apply_job_id ? <Navigate to={`/apply/${demo.apply_job_id}`} replace /> : <div className="center muted">Loading…</div>}
        />
        <Route
          path="/try/status"
          element={demo?.sample_status_token ? <Navigate to={`/status/${demo.sample_status_token}`} replace /> : <div className="center muted">Loading…</div>}
        />
        <Route path="/login" element={user ? <Navigate to="/" /> : <Login />} />
        <Route
          path="/*"
          element={
            user ? (
              <Shell>
                <Routes>
                  <Route path="/" element={<Jobs />} />
                  <Route path="/jobs/:jobId" element={<Board />} />
                  <Route path="/interviews" element={<MyInterviews />} />
                  <Route path="/analytics" element={<Analytics />} />
                  <Route path="/team" element={user.role === "admin" ? <Team /> : <Navigate to="/" />} />
                </Routes>
              </Shell>
            ) : (
              <Navigate to="/login" />
            )
          }
        />
      </Routes>
    </AuthContext.Provider>
  );
}

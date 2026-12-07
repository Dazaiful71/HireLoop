import { createContext, useContext, useEffect, useState } from "react";
import { Link, Navigate, Route, Routes, useNavigate } from "react-router-dom";
import { api, getToken, setToken } from "./api";
import Login from "./pages/Login";
import Jobs from "./pages/Jobs";
import Board from "./pages/Board";
import Analytics from "./pages/Analytics";
import Team from "./pages/Team";
import MyInterviews from "./pages/MyInterviews";

const AuthContext = createContext(null);
export const useAuth = () => useContext(AuthContext);

function Shell({ children }) {
  const { user, logout } = useAuth();
  return (
    <div className="shell">
      <header className="topbar">
        <Link to="/" className="brand">
          Hire<span>Loop</span>
        </Link>
        <nav>
          <Link to="/">Jobs</Link>
          <Link to="/interviews">My interviews</Link>
          <Link to="/analytics">Analytics</Link>
          {user.role === "admin" && <Link to="/team">Team</Link>}
        </nav>
        <div className="who">
          <span>
            {user.name} <em>{user.role}</em>
          </span>
          <button className="ghost" onClick={logout}>
            Log out
          </button>
        </div>
      </header>
      <main>{children}</main>
    </div>
  );
}

export default function App() {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(Boolean(getToken()));
  const navigate = useNavigate();

  useEffect(() => {
    if (!getToken()) return;
    api
      .me()
      .then(setUser)
      .catch(() => setToken(null))
      .finally(() => setLoading(false));
  }, []);

  const login = async (email, password) => {
    const { access_token } = await api.login(email, password);
    setToken(access_token);
    setUser(await api.me());
    navigate("/");
  };
  const logout = () => {
    setToken(null);
    setUser(null);
    navigate("/login");
  };

  if (loading) return <div className="center muted">Loading…</div>;

  return (
    <AuthContext.Provider value={{ user, login, logout }}>
      <Routes>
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

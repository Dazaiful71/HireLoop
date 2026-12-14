/*
 * Sign-in lives in an httpOnly cookie the server sets at login, so page scripts can't read the
 * token (an XSS bug can't steal it). Every request that changes something also sends the
 * X-HireLoop header: a form on another site can't add custom headers, which blocks CSRF.
 */
export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

let onSignedOut = () => {};
/** App.jsx registers what to do when the session expires mid-use (go back to the login page). */
export const setSignedOutHandler = (fn) => (onSignedOut = fn);

async function request(path, { method = "GET", body, form, raw, quiet = false } = {}) {
  const headers = {};
  if (method !== "GET") headers["X-HireLoop"] = "1";
  let payload;
  if (form) payload = form;
  else if (raw) {
    headers["Content-Type"] = "application/x-www-form-urlencoded";
    payload = raw;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }

  const res = await fetch(`/api${path}`, { method, headers, body: payload, credentials: "same-origin" });
  if (res.status === 401 && !quiet) onSignedOut();
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join(", ") : data.detail;
    const err = new ApiError(res.status, detail || `Request failed (${res.status})`);
    if (res.status === 429) err.retryAfter = Number(res.headers.get("Retry-After")) || null;
    throw err;
  }
  return data;
}

// Must match REJECTION_REASONS in backend/app/models.py.
export const REJECTION_REASONS = [
  "skills gap",
  "not enough experience",
  "failed interview",
  "communication",
  "salary expectations",
  "candidate withdrew",
  "position filled",
  "doesn't meet requirements",
  "other",
];

export const api = {
  setupStatus: () => request("/auth/setup"),
  register: (body) => request("/auth/register", { method: "POST", body }),
  login: (email, password) =>
    request("/auth/login", { method: "POST", raw: new URLSearchParams({ username: email, password }), quiet: true }),
  logout: () => request("/auth/logout", { method: "POST", quiet: true }),
  me: () => request("/auth/me", { quiet: true }),
  demoInfo: () => request("/demo", { quiet: true }),
  demoLogin: (role) => request("/auth/demo", { method: "POST", body: { role }, quiet: true }),
  health: () => request("/health", { quiet: true }),
  users: () => request("/users"),
  inviteUser: (body) => request("/users", { method: "POST", body }),
  updateUser: (id, body) => request(`/users/${id}`, { method: "PATCH", body }),
  team: () => request("/team"),
  myInterviews: () => request("/me/interviews"),

  jobs: () => request("/jobs"),
  job: (id) => request(`/jobs/${id}`),
  createJob: (body) => request("/jobs", { method: "POST", body }),
  updateJob: (id, body) => request(`/jobs/${id}`, { method: "PATCH", body }),
  closeJob: (id) => request(`/jobs/${id}/close`, { method: "POST" }),
  setRequirements: (id, body) => request(`/jobs/${id}/requirements`, { method: "PUT", body }),

  candidates: (jobId) => request(`/jobs/${jobId}/candidates`),
  candidate: (id) => request(`/candidates/${id}`),
  uploadResume: (jobId, file) => {
    const form = new FormData();
    form.append("file", file);
    return request(`/jobs/${jobId}/candidates`, { method: "POST", form });
  },
  updateCandidate: (id, body) => request(`/candidates/${id}`, { method: "PATCH", body }),
  moveStage: (id, stage, reason) => request(`/candidates/${id}/stage`, { method: "POST", body: { stage, reason } }),
  assignInterviewers: (id, userIds) =>
    request(`/candidates/${id}/interviewers`, { method: "PUT", body: { user_ids: userIds } }),
  addFeedback: (id, body) => request(`/candidates/${id}/feedback`, { method: "POST", body }),
  deleteCandidate: (id) => request(`/candidates/${id}`, { method: "DELETE" }),
  rescore: (id) => request(`/candidates/${id}/rescore`, { method: "POST" }),
  previewImport: (jobId, file, mapping) => {
    const form = new FormData();
    form.append("file", file);
    if (mapping) form.append("mapping", JSON.stringify(mapping));
    return request(`/jobs/${jobId}/import/preview`, { method: "POST", form });
  },
  runImport: (jobId, file, mapping, zip) => {
    const form = new FormData();
    form.append("file", file);
    form.append("mapping", JSON.stringify(mapping));
    if (zip) form.append("zip", zip);
    return request(`/jobs/${jobId}/import`, { method: "POST", form });
  },
  brief: (id, refresh = false) =>
    request(`/candidates/${id}/brief${refresh ? "?refresh=true" : ""}`, { method: "POST" }),

  jobAnalytics: (jobId) => request(`/analytics/jobs/${jobId}`),
  overview: () => request("/analytics/overview"),

  // Candidate-facing pages: no sign-in.
  publicJob: (jobId) => request(`/public/jobs/${jobId}`, { quiet: true }),
  apply: (jobId, form) => request(`/public/jobs/${jobId}/apply`, { method: "POST", form, quiet: true }),
  applicationStatus: (token) => request(`/public/status/${encodeURIComponent(token)}`, { quiet: true }),
};

/** Opens the original resume in a new tab. Fetched as a blob so the browser shows the PDF inline. */
export async function openResume(candidateId) {
  const tab = window.open("", "_blank"); // open now, inside the click, so popup blockers allow it
  const res = await fetch(`/api/candidates/${candidateId}/resume`, { credentials: "same-origin" });
  if (!res.ok) {
    tab?.close();
    const data = await res.json().catch(() => ({}));
    throw new ApiError(res.status, data.detail || "Could not open the resume");
  }
  const url = URL.createObjectURL(await res.blob());
  if (tab) tab.location.href = url;
  else window.location.assign(url);
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

export function boardSocketUrl(jobId) {
  const proto = window.location.protocol === "https:" ? "wss" : "ws";
  // No token in the URL (URLs end up in proxy logs); the browser sends the session cookie with the handshake.
  return `${proto}://${window.location.host}/api/ws/jobs/${jobId}`;
}

/** Public links a recruiter shares. */
export const applyLink = (jobId) => `${window.location.origin}/apply/${jobId}`;
export const statusLink = (token) => `${window.location.origin}/status/${token}`;

export const DEMO_GUIDE_URL = "https://github.com/Dazaiful71/HireLoop/blob/main/docs/DEMO_GUIDE.md";

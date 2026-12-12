const TOKEN_KEY = "hireloop_token";

export const getToken = () => localStorage.getItem(TOKEN_KEY);
export const setToken = (t) => (t ? localStorage.setItem(TOKEN_KEY, t) : localStorage.removeItem(TOKEN_KEY));

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

async function request(path, { method = "GET", body, form, raw } = {}) {
  const headers = {};
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  let payload;
  if (form) payload = form;
  else if (raw) {
    headers["Content-Type"] = "application/x-www-form-urlencoded";
    payload = raw;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }

  const res = await fetch(`/api${path}`, { method, headers, body: payload });
  if (res.status === 401 && token) {
    setToken(null);
    window.location.assign("/login");
  }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join(", ") : data.detail;
    throw new ApiError(res.status, detail || `Request failed (${res.status})`);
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
    request("/auth/login", { method: "POST", raw: new URLSearchParams({ username: email, password }) }),
  me: () => request("/auth/me"),
  users: () => request("/users"),
  inviteUser: (body) => request("/users", { method: "POST", body }),
  updateUser: (id, body) => request(`/users/${id}`, { method: "PATCH", body }),
  team: () => request("/team"),
  myInterviews: () => request("/me/interviews"),

  jobs: () => request("/jobs"),
  job: (id) => request(`/jobs/${id}`),
  createJob: (body) => request("/jobs", { method: "POST", body }),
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
  brief: (id, refresh = false) =>
    request(`/candidates/${id}/brief${refresh ? "?refresh=true" : ""}`, { method: "POST" }),

  jobAnalytics: (jobId) => request(`/analytics/jobs/${jobId}`),
  overview: () => request("/analytics/overview"),
};

/** Opens the original resume in a new tab. It needs the auth header, so it's fetched as a blob. */
export async function openResume(candidateId) {
  const tab = window.open("", "_blank"); // open now, inside the click, so popup blockers allow it
  const res = await fetch(`/api/candidates/${candidateId}/resume`, {
    headers: { Authorization: `Bearer ${getToken()}` },
  });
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
  return `${proto}://${window.location.host}/api/ws/jobs/${jobId}?token=${encodeURIComponent(getToken() || "")}`;
}

const BASE = "/api";

export class ApiError extends Error {
  constructor(message, status, offline = false) {
    super(message);
    this.status = status;
    this.offline = offline;
  }
}

async function request(path, options = {}) {
  let res;
  try {
    res = await fetch(BASE + path, { headers: { "Content-Type": "application/json" }, ...options });
  } catch {
    throw new ApiError("Backend is unreachable. Check that the API is running on port 8000.", 0, true);
  }
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    let detail = body?.detail ?? res.statusText;
    if (Array.isArray(detail)) detail = detail.map((d) => `${d.loc?.slice(1).join(".")}: ${d.msg}`).join("; ");
    throw new ApiError(String(detail), res.status);
  }
  return body;
}

const json = (method, body) => ({ method, body: JSON.stringify(body) });

export const api = {
  listJunctions: () => request("/junctions"),
  getJunction: (id) => request(`/junctions/${id}`),
  createJunction: (payload) => request("/junctions", json("POST", payload)),
  sendEvent: (evt) => request("/telemetry/events", json("POST", evt)),
  sendCommand: (id, payload) => request(`/junctions/${id}/commands`, json("POST", payload)),
  history: (id, filters) => {
    const qs = new URLSearchParams();
    Object.entries(filters).forEach(([k, v]) => v && qs.set(k, v));
    return request(`/junctions/${id}/history?${qs}`);
  },
  ack: (payload) => request("/controller/ack", json("POST", payload)),
  setBehavior: (payload) => request("/controller/behavior", json("PUT", payload)),
};

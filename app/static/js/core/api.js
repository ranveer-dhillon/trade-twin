// The only place that calls the server. Errors carry a message ready to show the user.
import { bus } from "./bus.js";

export class ApiError extends Error {
  constructor(message, status = 0) { super(message); this.status = status; }  // status 0: no answer
}

export async function api(path, { timeout = 30000, signal, ...options } = {}) {
  const limit = AbortSignal.timeout(timeout);
  let r, body;
  try {
    r = await fetch("/api" + path, { ...options, signal: signal ? AbortSignal.any([signal, limit]) : limit });
    body = r.status === 204 ? null : await r.json().catch((e) => { if (e.name === "SyntaxError") return {}; throw e; });
  } catch {
    if (signal?.aborted) throw new ApiError("");  // the user moved on: nothing to say
    throw new ApiError(limit.aborted ? "Swingdesk took too long to answer. Try again."
      : "Swingdesk is not reachable. Check that it is still running, then reload this page.");
  }
  if (r.ok) return body;
  if (r.status === 401) bus.emit("unauthorized");
  const d = body?.detail;
  throw new ApiError(Array.isArray(d) ? d.map((x) => `${x.loc.at(-1)}: ${x.msg}`).join("; ")
    : d || `Request failed (${r.status})`, r.status);
}

export const send = (method, data) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });

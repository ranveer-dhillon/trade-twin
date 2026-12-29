// The only place that calls the server. Errors carry a message ready to show the user.
import { bus } from "./bus.js";

export class ApiError extends Error {
  constructor(message, status = 0) { super(message); this.status = status; }  // status 0: no answer
}

// Turns the server's list of rejected fields into sentences.
const FIELDS = { markets: "Markets", execution_id: "Trade", execution_ids: "Trades", plan_id: "Plan",
  account_size: "Account size", risk_per_trade_pct: "Risk per trade", risk_pct: "Risk per trade",
  holding_sessions: "Holding period", breakout_volume_multiple: "Breakout volume multiple",
  account_currency: "Account currency", default_currency: "Default currency", slippage_pct: "Slippage",
  oos_pct: "Out-of-sample share", symbol: "Ticker", symbols: "Tickers", fx_to_cad: "Exchange rate",
  max_hold: "Longest hold", max_positions: "Most positions", stop_atr: "Stop distance", target_r: "Target" };
// The server sends only the type and its own sentence, so limits are read out of the sentence.
const number = () => "must be a number", whole = () => "must be a whole number", date = () => "must be a date";
const PROBLEMS = {
  missing: () => "is required", too_short: (n) => `needs at least ${n}`, too_long: (n) => `allows at most ${n}`,
  string_too_short: (n) => n > 1 ? `needs at least ${n} characters` : "is required",
  string_too_long: (n) => `must be ${n} characters or fewer`,
  int_type: whole, int_parsing: whole, int_from_float: whole, float_type: number, float_parsing: number, finite_number: number,
  greater_than: (n) => `must be more than ${n}`, greater_than_equal: (n) => `must be ${n} or more`,
  less_than: (n) => `must be less than ${n}`, less_than_equal: (n) => `must be ${n} or less`,
  date_type: date, date_parsing: date, date_from_datetime_parsing: date,
};
function plain({ loc = [], type, msg = "" }) {
  if (type === "value_error") return msg.replace(/^Value error, /, "");  // the app's own wording
  const name = [...loc].reverse().find((x) => typeof x === "string" && !["body", "query", "path"].includes(x));
  const label = name ? FIELDS[name] ?? name[0].toUpperCase() + name.slice(1).replaceAll("_", " ") : "The request";
  if (type === "literal_error") return `${label} ${msg.replace(/^Input should be/, "must be")}.`;
  const limit = msg.match(/(?:at least|at most|than or equal to|than) (-?\d+(?:\.\d+)?)/)?.[1];
  const problem = PROBLEMS[type];
  return `${label} ${problem && (limit != null || !problem.length) ? problem(limit) : "is not valid"}.`;
}

let answered = false;  // a protected request has worked, so a later 401 means the session ran out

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
  const signIn = path.startsWith("/auth/");
  if (r.ok) { answered ||= !signIn; return body; }
  const d = body?.detail;
  if (r.status === 401 && !signIn) {
    bus.emit("unauthorized", { midUse: answered });
    if (answered) throw new ApiError("Your session ended. Sign in again.", 401);
  }
  throw new ApiError(Array.isArray(d) ? d.map(plain).join(" ") : d || `Request failed (${r.status})`, r.status);
}

export const send = (method, data) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });

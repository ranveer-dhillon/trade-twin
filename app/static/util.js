// Shared helpers. All values come from the API; the pages format and draw them, and compute none.
// Remote text goes in through textContent only, never as HTML.
export const $ = (id) => document.getElementById(id);
export const el = (tag, text, props = {}) => Object.assign(document.createElement(tag), { textContent: text ?? "" }, props);
export const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
export const num = (v, d = 2) => v == null ? "N/A" : v.toLocaleString("en-CA", { minimumFractionDigits: d, maximumFractionDigits: d });
export const compact = (v) => v == null ? "N/A" : v.toLocaleString("en-CA", { notation: "compact", maximumFractionDigits: 1 });
export const priceDigits = (v) => v != null && v < 1 ? 4 : 2;
export const when = (s) => s ? new Date(s).toLocaleString("en-CA", { dateStyle: "medium", timeStyle: "short" }) : "never";

export async function api(path, options) {
  const r = await fetch("/api" + path, options);
  if (r.status === 204) return null;
  const body = await r.json().catch(() => ({}));
  if (!r.ok) {
    const d = body.detail;
    throw new Error(Array.isArray(d) ? d.map((x) => `${x.loc.at(-1)}: ${x.msg}`).join("; ") : d || `Request failed (${r.status})`);
  }
  return body;
}
export const send = (method, data) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
export function say(id, text, error = false) { $(id).textContent = text; $(id).classList.toggle("error", error); }
export function table(headers, rows, numeric = false) {
  const t = el("table"); if (numeric) t.className = "num";
  const head = t.createTHead().insertRow();
  headers.forEach((h) => head.append(el("th", h, { scope: "col" })));
  const body = t.createTBody();
  rows.forEach((cells) => { const tr = body.insertRow(); cells.forEach((c) => { const td = tr.insertCell(); c instanceof Node ? td.append(c) : td.textContent = c; }); });
  return t;
}

const UNITS = {
  "%": (v) => num(v, 1) + "%", x: (v) => num(v), n: (v) => num(v, 1), price: (v) => num(v, priceDigits(v)), money: compact,
};
export const fmt = (v, unit) => v == null ? "N/A" : UNITS[unit](v);
export const SETUP = { pullback: "Pullback", breakout: "Breakout" };
export const openChart = (symbol) => { location.hash = "#chart/" + encodeURIComponent(symbol); };
export function tickerLink(symbol) { return el("a", symbol, { href: "#chart/" + encodeURIComponent(symbol) }); }

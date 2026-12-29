// Watchlist and screener pages.
import { $, SETUP, api, el, fmt, num, priceDigits, say, send, table, tickerLink, when } from "./util.js";

const trend = (r) => r.uptrend == null ? "N/A" : r.uptrend ? "▲ Up" : "– Not up";
const tags = (r) => r.setups.map((s) => SETUP[s]).join(", ") || "–";

// ---- watchlist ----
export async function isWatched(symbol) { return (await api("/watchlist")).some((w) => w.symbol === symbol); }
export async function toggleWatch(symbol) {
  if (await isWatched(symbol)) await api("/watchlist/" + encodeURIComponent(symbol), { method: "DELETE" });
  else await api("/watchlist", send("POST", { symbol }));
}
const WATCH_COLS = [["change_1d", "1 day", "%"], ["change_20d", "20 sessions", "%"], ["rsi", "RSI", "n"], ["from_high", "From 52w high", "%"], ["rel_volume", "Volume ÷ avg", "x"], ["pe", "P/E", "x"], ["revenue_growth", "Rev. growth", "%"], ["market_cap", "Market cap", "money"]];
let watchRun = 0;
export async function loadWatchlist() {
  const run = ++watchRun, box = $("watch-table");
  let items;
  try { items = await api("/watchlist"); } catch (e) { return say("watch-msg", e.message, true); }
  if (run !== watchRun) return;
  if (!items.length) return box.replaceChildren(el("p", "Your watchlist is empty. Add a ticker above, or use the button on a chart.", { className: "muted" }));
  const t = table(["Ticker", "Price", ...WATCH_COLS.map((c) => c[1]), "Trend", "Setup", "Data", ""], items.map((i) => [tickerLink(i.symbol), "Loading…"]), true);
  box.replaceChildren(t);
  // One at a time: a slow or failing ticker never hides the others.
  for (const [n, item] of items.entries()) {
    const tr = t.tBodies[0].rows[n], remove = el("button", "Remove", { type: "button" });
    remove.setAttribute("aria-label", "Remove " + item.symbol);
    remove.onclick = async () => { try { await api("/watchlist/" + encodeURIComponent(item.symbol), { method: "DELETE" }); loadWatchlist(); } catch (e) { say("watch-msg", e.message, true); } };
    let cells;
    try {
      const r = await api("/row/" + encodeURIComponent(item.symbol));
      const name = el("span"); name.append(tickerLink(r.symbol), el("small", r.name ?? ""));
      const data = el("span", `${r.status === "stale" ? "⚠ Stale, " : ""}${r.as_of} close`); data.append(el("small", r.warning ?? `fetched ${when(r.fetched_at)}`));
      cells = [name, `${num(r.close, priceDigits(r.close))} ${r.currency ?? ""}`, ...WATCH_COLS.map(([k, , u]) => fmt(r[k], u)), trend(r), tags(r), data, remove];
    } catch (e) { cells = [tickerLink(item.symbol), "N/A", ...WATCH_COLS.map(() => "N/A"), "N/A", "N/A", e.message, remove]; }
    if (run !== watchRun) return;
    tr.replaceChildren(...cells.map((c) => { const td = el("td"); td.append(c); return td; }));
  }
}
$("watch-form").onsubmit = async (e) => {
  e.preventDefault();
  say("watch-msg", "Checking ticker…");
  try { const r = await api("/watchlist", send("POST", { symbol: $("watch-symbol").value })); e.target.reset(); say("watch-msg", `${r.symbol} added.`); loadWatchlist(); }
  catch (err) { say("watch-msg", err.message, true); }
};

// ---- screener ----
const form = $("screen-form");
let options = null, polling = null, last = null, sort = null;
const chosenLists = () => [...document.querySelectorAll("#scan-lists input:checked")].map((c) => c.value);

export async function loadScreener() {
  if (!options) {
    try {
      const [o, settings] = await Promise.all([api("/screener"), api("/settings")]);
      options = o;
      const check = (value, text, checked) => { const l = el("label", "", { className: "check" }); l.append(el("input", "", { type: "checkbox", value, checked }), " " + text); return l; };
      $("scan-lists").replaceChildren(...o.lists.map((l) => check(l.key, `${l.label} (${l.count})`, settings.markets.includes(l.market))), check("watchlist", "My watchlist", true));
      form.elements.sector.append(...o.sectors.map((s) => el("option", s, { value: s })));
      for (const f of o.fields) {
        const unit = { "%": " (%)", money: " (millions)" }[f.unit] ?? "", scale = f.unit === "money" ? 1e6 : 1;
        const row = el("div", "", { className: "range" }); row.append(el("span", f.label + unit));
        for (const side of ["min", "max"]) {
          const i = el("input", "", { type: "number", step: "any", placeholder: side, name: `${f.key}.${side}` });
          i.dataset.scale = scale; i.setAttribute("aria-label", `${f.label}${unit}, ${side}`); row.append(i);
        }
        $(f.group === "Technical" ? "ranges-technical" : "ranges-fundamental").append(row);
      }
    } catch (e) { options = null; return say("screen-msg", e.message, true); }
  }
  pollScan();
}

async function pollScan() {
  clearTimeout(polling);
  let s;
  try { s = await api("/scan"); } catch (e) { return say("scan-msg", e.message, true); }
  $("scan-btn").disabled = s.running; $("scan-stop").hidden = !s.running;
  $("scan-bar").hidden = !s.running; $("scan-bar").max = s.total || 1; $("scan-bar").value = s.done;
  const failed = s.failed.length ? ` ${s.failed.length} had problems: ${s.failed.slice(0, 8).map((f) => f.symbol).join(", ")}${s.failed.length > 8 ? "…" : ""}.` : "";
  if (s.running) { say("scan-msg", `${s.done} of ${s.total}, now ${s.current ?? "starting"}.${failed}`); polling = setTimeout(pollScan, 1500); }
  else if (s.message) say("scan-msg", `${s.message} ${s.done} of ${s.total} processed.${failed}`);
}
$("scan-btn").onclick = async () => {
  const lists = chosenLists();
  if (!lists.length) return say("scan-msg", "Choose at least one list.", true);
  try { await api("/scan", send("POST", { lists })); pollScan(); } catch (e) { say("scan-msg", e.message, true); }
};
$("scan-stop").onclick = () => api("/scan", { method: "DELETE" }).catch((e) => say("scan-msg", e.message, true));

const BASE = [["close", "Price", "price"], ["change_1d", "1 day", "%"], ["rsi", "RSI", "n"], ["rel_volume", "Volume ÷ avg", "x"], ["from_high", "From 52w high", "%"], ["market_cap", "Market cap", "money"], ["pe", "P/E", "x"]];
function drawResults() {
  const used = Object.keys(last.ranges).filter((k) => !BASE.some((b) => b[0] === k)).map((k) => { const f = options.fields.find((x) => x.key === k); return [k, f.label, f.unit]; });
  const cols = [...BASE, ...used], rows = [...last.rows];
  if (sort) rows.sort((a, b) => (a[sort.key] == null) - (b[sort.key] == null) || (a[sort.key] - b[sort.key]) * sort.dir);
  const heads = cols.map(([k, l]) => {
    const b = el("button", l + (sort?.key === k ? (sort.dir < 0 ? " ▼" : " ▲") : ""), { type: "button", className: "sort" });
    b.onclick = () => { sort = { key: k, dir: sort?.key === k ? -sort.dir : -1 }; drawResults(); };
    return b;
  });
  const t = table(["Ticker", "Setup", ...cols.map(() => ""), "Trend", "Sector", "Close of"], rows.map((r) => {
    const name = el("span"); name.append(tickerLink(r.symbol), el("small", r.name ?? ""));
    return [name, tags(r), ...cols.map(([k, , u]) => k === "close" || k === "market_cap" ? `${fmt(r[k], u)}${r[k] == null ? "" : " " + (r.currency ?? "")}` : fmt(r[k], u)), trend(r), r.sector ?? "N/A", r.as_of];
  }), true);
  heads.forEach((b, i) => { const th = t.tHead.rows[0].cells[i + 2]; th.append(b); if (sort?.key === cols[i][0]) th.ariaSort = sort.dir < 0 ? "descending" : "ascending"; });
  $("screen-table").replaceChildren(rows.length ? t : el("p", "No matches.", { className: "muted" }));
}
form.onsubmit = async (e) => {
  e.preventDefault();
  const f = new FormData(form), ranges = {}, lists = chosenLists();
  if (!lists.length) return say("screen-msg", "Choose at least one list under Data.", true);
  form.querySelectorAll(".range input").forEach((i) => {
    if (i.value === "") return;
    const [key, side] = i.name.split("."); (ranges[key] ??= {})[side] = +i.value * +i.dataset.scale;
  });
  say("screen-msg", "Screening…");
  try {
    const r = await api("/screener", send("POST", { lists, setups: f.getAll("setups"), uptrend: f.has("uptrend"), sectors: f.get("sector") ? [f.get("sector")] : [], ranges }));
    last = { ...r, ranges };
    const notes = [`${r.rows.length} match${r.rows.length === 1 ? "" : "es"} from ${r.downloaded - r.stale} of ${r.universe} stocks with current data.`];
    if (r.downloaded < r.universe) notes.push(`${r.universe - r.downloaded} not downloaded yet.`);
    if (r.stale) notes.push(`${r.stale} skipped because their prices are out of date; download the latest data.`);
    if (r.excluded_na) notes.push(`${r.excluded_na} left out because a filtered value is N/A.`);
    if (r.missing_fundamentals) notes.push(`${r.missing_fundamentals} have no fundamentals downloaded.`);
    say("screen-msg", notes.join(" ")); drawResults();
  } catch (err) { say("screen-msg", err.message, true); $("screen-table").replaceChildren(); }
};

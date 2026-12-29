import { api, send } from "../core/api.js";
import { build, el, say } from "../core/dom.js";
import { SETUP, fmt } from "../core/format.js";
import { change, check, dataTable, errorState, loading, pageHeader, progressBar } from "../core/ui.js";

export const title = "Scanner";
export const nav = "Scanner";
export const group = "Research";
export const icon = "scan";
export const styles = true;

const BASE = [["close", "Price", "price", 1], ["change_1d", "1 day", "%", 1], ["rsi", "RSI", "n", 2], ["rel_volume", "Volume ÷ avg", "x", 2], ["from_high", "From 52w high", "%", 3], ["market_cap", "Market cap", "money", 3], ["pe", "P/E", "x", 3]];
const trend = (r) => r.uptrend == null ? "N/A" : r.uptrend ? "Up" : "Not up";
const MARKUP = `
<div id="head"></div>
<div id="screen-state"></div>
<details class="panel" id="data-box" open><summary>1. Data</summary>
  <div class="toolbar"><span id="scan-lists" class="checks"></span>
    <button id="scan-btn" type="button">Download latest data</button><button id="scan-stop" type="button" hidden>Stop</button></div>
  <div id="scan-bar" hidden></div>
  <p id="scan-msg" role="status" class="small"></p>
  <p class="muted small">The scanner only reads data already downloaded. The first full download takes roughly 15 minutes for both lists; later ones fetch only what is out of date.</p>
</details>
<form id="screen-form" class="section">
  <details class="panel" id="filter-box"><summary>2. Filters</summary>
    <div class="toolbar">
      <span class="checks" id="setup-checks"></span>
      <div class="field"><label for="sector">Sector</label><select id="sector" name="sector"><option value="">All sectors</option></select></div>
    </div>
    <div id="ranges-technical" class="ranges"></div>
    <p class="muted small">Prices, value traded and market cap are in each stock's own currency (USD or CAD).</p>
    <details><summary>Fundamental filters</summary><div id="ranges-fundamental" class="ranges"></div></details>
  </details>
  <div class="toolbar"><button class="btn-primary">Run screen</button><button type="reset">Clear filters</button></div>
</form>
<div id="screen-msg" role="status"></div>
<div id="screen-table"></div>
<details class="section"><summary>How setups are defined</summary>
  <ul class="small">
    <li><b>Uptrend:</b> close above the 200-day average, 50-day above 200-day, and the 50-day higher than 20 sessions ago.</li>
    <li><b>Pullback:</b> in an uptrend, at least 1.5 ATR below the 20-day high, no more than 0.5 ATR above the 20-day average, still at or above the 50-day average, RSI 35 to 60.</li>
    <li><b>Breakout:</b> close above the highest high of the previous 50 sessions and the 50-day average, in the upper half of the day's range, on volume at least your multiple (Settings) of the previous 20-day average.</li>
    <li>Only completed sessions count. Half-day sessions have low volume, so breakouts on them are usually missed. These rules find candidates; they are not backtested yet and are not recommendations.</li>
  </ul>
</details>`;

// Built once and re-attached, so filters and results survive leaving the page.
let dom = null, $, form, bar, options = null, polling = null, last = null, sort = null, visible = false;
const chosenLists = () => [...dom.querySelectorAll("#scan-lists input:checked")].map((c) => c.value);

export async function mount(root) {
  dom ??= create();
  root.append(dom);
  visible = true;
  await load();
}

export function unmount() { visible = false; clearTimeout(polling); }

async function load() {
  if (!options) {
    $("screen-state").replaceChildren(loading("Loading screener options", 2));
    try {
      const [o, settings] = await Promise.all([api("/screener"), api("/settings")]);
      if (options) return pollScan();  // a second visit finished first
      options = o;
      const box = (value, text, checked) => check(text, { value, checked });
      $("scan-lists").replaceChildren(...o.lists.map((l) => box(l.key, `${l.label} (${l.count})`, settings.markets.includes(l.market))), box("watchlist", "My watchlist", true));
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
      $("screen-state").replaceChildren();
    } catch (e) {
      options = null;
      if (e.message) $("screen-state").replaceChildren(errorState(e.message, { onRetry: load }));
      return;
    }
  }
  pollScan();
}

async function pollScan() {
  clearTimeout(polling);
  let s;
  try { s = await api("/scan"); } catch (e) { return say($("scan-msg"), e.message, true); }
  $("scan-btn").disabled = s.running; $("scan-stop").hidden = !s.running;
  $("scan-bar").hidden = !s.running; bar.set(s.done, s.total, `${s.done} of ${s.total}`);
  const failed = s.failed.length ? ` ${s.failed.length} had problems: ${s.failed.slice(0, 8).map((f) => f.symbol).join(", ")}${s.failed.length > 8 ? "…" : ""}.` : "";
  if (s.running) { say($("scan-msg"), `${s.done} of ${s.total}, now ${s.current ?? "starting"}.${failed}`); if (visible) polling = setTimeout(pollScan, 1500); }
  else if (s.message) say($("scan-msg"), `${s.message} ${s.done} of ${s.total} processed.${failed}`);
}

function drawResults() {
  const used = Object.keys(last.ranges).filter((k) => !BASE.some((b) => b[0] === k)).map((k) => { const f = options.fields.find((x) => x.key === k); return [k, f.label, f.unit, 2]; });
  const show = (k, u) => (r) => k === "change_1d" ? change(r[k], { digits: 1 })
    : k === "close" || k === "market_cap" ? `${fmt(r[k], u)}${r[k] == null ? "" : " " + (r.currency ?? "")}` : fmt(r[k], u);
  $("screen-table").replaceChildren(dataTable({
    label: "Matches", rows: last.rows, sort, onSort: (s) => sort = s, empty: "No matches. Loosen a filter or add a list.",
    href: (r) => `#chart/${encodeURIComponent(r.symbol)}`,
    columns: [
      { key: "symbol", label: "Ticker", cell: (r) => [el("b", r.symbol), el("small", r.name ?? "")], value: (r) => r.symbol },
      { key: "setups", label: "Setup", cell: (r) => r.setups.map((s) => SETUP[s]).join(", ") || "None", value: (r) => r.setups.join() || null },
      ...[...BASE, ...used].map(([k, label, u, priority]) => ({ key: k, label, numeric: true, priority, cell: show(k, u), value: (r) => r[k] })),
      { key: "uptrend", label: "Trend", priority: 3, cell: trend, value: trend },
      { key: "sector", label: "Sector", priority: 3, cell: (r) => r.sector ?? "N/A", value: (r) => r.sector },
      { key: "as_of", label: "Close of", value: (r) => r.as_of }],
  }));
}

function create() {
  const box = el("div");
  $ = build(box, MARKUP);
  form = $("screen-form");
  $("head").append(pageHeader("Scanner"));
  bar = progressBar("Download progress");
  $("scan-bar").append(bar);
  $("setup-checks").append(check("Pullback setup", { name: "setups", value: "pullback" }), check("Breakout setup", { name: "setups", value: "breakout" }), check("In an uptrend", { name: "uptrend" }));
  // Filters start open where there is room.
  $("filter-box").open = matchMedia("(min-width: 761px)").matches;
  $("scan-btn").onclick = async () => {
    const lists = chosenLists();
    if (!lists.length) return say($("scan-msg"), "Choose at least one list.", true);
    try { await api("/scan", send("POST", { lists })); pollScan(); } catch (e) { say($("scan-msg"), e.message, true); }
  };
  $("scan-stop").onclick = () => api("/scan", { method: "DELETE" }).catch((e) => say($("scan-msg"), e.message, true));
  form.onsubmit = async (e) => {
    e.preventDefault();
    const f = new FormData(form), ranges = {}, lists = chosenLists();
    if (!lists.length) return say($("screen-msg"), "Choose at least one list under Data.", true);
    form.querySelectorAll(".range input").forEach((i) => {
      if (i.value === "") return;
      const [key, side] = i.name.split("."); (ranges[key] ??= {})[side] = +i.value * +i.dataset.scale;
    });
    say($("screen-msg"), "");
    $("screen-table").replaceChildren(loading("Screening", 6));
    try {
      const r = await api("/screener", send("POST", { lists, setups: f.getAll("setups"), uptrend: f.has("uptrend"), sectors: f.get("sector") ? [f.get("sector")] : [], ranges }));
      last = { ...r, ranges };
      const notes = [`${r.rows.length} match${r.rows.length === 1 ? "" : "es"} from ${r.downloaded - r.stale} of ${r.universe} stocks with current data.`];
      if (r.downloaded < r.universe) notes.push(`${r.universe - r.downloaded} not downloaded yet.`);
      if (r.stale) notes.push(`${r.stale} skipped because their prices are out of date; download the latest data.`);
      if (r.excluded_na) notes.push(`${r.excluded_na} left out because a filtered value is N/A.`);
      if (r.missing_fundamentals) notes.push(`${r.missing_fundamentals} have no fundamentals downloaded.`);
      say($("screen-msg"), notes.join(" ")); drawResults();
    } catch (err) { $("screen-table").replaceChildren(err.message ? errorState(err.message, { title: "The screen did not run", onRetry: () => form.requestSubmit() }) : ""); }
  };
  return box;
}

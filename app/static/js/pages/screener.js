import { api, send } from "../core/api.js";
import { build, el, say, table, tickerLink } from "../core/dom.js";
import { SETUP, fmt } from "../core/format.js";

export const title = "Screener";
export const nav = "Screener";
export const styles = true;

const BASE = [["close", "Price", "price"], ["change_1d", "1 day", "%"], ["rsi", "RSI", "n"], ["rel_volume", "Volume ÷ avg", "x"], ["from_high", "From 52w high", "%"], ["market_cap", "Market cap", "money"], ["pe", "P/E", "x"]];
const trend = (r) => r.uptrend == null ? "N/A" : r.uptrend ? "▲ Up" : "– Not up";
const MARKUP = `
<h1>Screener</h1>
<fieldset class="wide"><legend>1. Data</legend>
  <div class="row"><span id="scan-lists" class="checks"></span>
    <button id="scan-btn" type="button">Download latest data</button><button id="scan-stop" type="button" hidden>Stop</button></div>
  <progress id="scan-bar" hidden></progress>
  <p id="scan-msg" role="status" class="small"></p>
  <p class="muted small">The screener only reads data already downloaded. The first full download takes roughly 15 minutes for both lists; later ones fetch only what is out of date.</p>
</fieldset>
<form id="screen-form">
  <fieldset class="wide"><legend>2. Filters</legend>
    <div class="row">
      <span class="checks"><label class="check"><input type="checkbox" name="setups" value="pullback"> Pullback setup</label>
      <label class="check"><input type="checkbox" name="setups" value="breakout"> Breakout setup</label>
      <label class="check"><input type="checkbox" name="uptrend"> In an uptrend</label></span>
      <label>Sector <select name="sector"><option value="">All sectors</option></select></label>
    </div>
    <div id="ranges-technical" class="ranges"></div>
    <p class="muted small">Prices, value traded and market cap are in each stock's own currency (USD or CAD).</p>
    <details><summary>Fundamental filters</summary><div id="ranges-fundamental" class="ranges"></div></details>
    <div class="row"><button>Run screen</button><button type="reset" class="plain">Clear filters</button></div>
  </fieldset>
</form>
<p id="screen-msg" role="status"></p>
<div id="screen-table" class="scroll"></div>
<details><summary>How setups are defined</summary>
  <ul class="small">
    <li><b>Uptrend:</b> close above the 200-day average, 50-day above 200-day, and the 50-day higher than 20 sessions ago.</li>
    <li><b>Pullback:</b> in an uptrend, at least 1.5 ATR below the 20-day high, no more than 0.5 ATR above the 20-day average, still at or above the 50-day average, RSI 35 to 60.</li>
    <li><b>Breakout:</b> close above the highest high of the previous 50 sessions and the 50-day average, in the upper half of the day's range, on volume at least your multiple (Settings) of the previous 20-day average.</li>
    <li>Only completed sessions count. Half-day sessions have low volume, so breakouts on them are usually missed. These rules find candidates; they are not backtested yet (Milestone 5) and are not recommendations.</li>
  </ul>
</details>`;

// Built once and re-attached, so filters and results survive leaving the page.
let dom = null, $, form, options = null, polling = null, last = null, sort = null, visible = false;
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
    try {
      const [o, settings] = await Promise.all([api("/screener"), api("/settings")]);
      if (options) return pollScan();  // a second visit finished first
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
    } catch (e) { options = null; return say($("screen-msg"), e.message, true); }
  }
  pollScan();
}

async function pollScan() {
  clearTimeout(polling);
  let s;
  try { s = await api("/scan"); } catch (e) { return say($("scan-msg"), e.message, true); }
  $("scan-btn").disabled = s.running; $("scan-stop").hidden = !s.running;
  $("scan-bar").hidden = !s.running; $("scan-bar").max = s.total || 1; $("scan-bar").value = s.done;
  const failed = s.failed.length ? ` ${s.failed.length} had problems: ${s.failed.slice(0, 8).map((f) => f.symbol).join(", ")}${s.failed.length > 8 ? "…" : ""}.` : "";
  if (s.running) { say($("scan-msg"), `${s.done} of ${s.total}, now ${s.current ?? "starting"}.${failed}`); if (visible) polling = setTimeout(pollScan, 1500); }
  else if (s.message) say($("scan-msg"), `${s.message} ${s.done} of ${s.total} processed.${failed}`);
}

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
    return [name, r.setups.map((s) => SETUP[s]).join(", ") || "–", ...cols.map(([k, , u]) => k === "close" || k === "market_cap" ? `${fmt(r[k], u)}${r[k] == null ? "" : " " + (r.currency ?? "")}` : fmt(r[k], u)), trend(r), r.sector ?? "N/A", r.as_of];
  }), true);
  heads.forEach((b, i) => { const th = t.tHead.rows[0].cells[i + 2]; th.append(b); if (sort?.key === cols[i][0]) th.ariaSort = sort.dir < 0 ? "descending" : "ascending"; });
  $("screen-table").replaceChildren(rows.length ? t : el("p", "No matches.", { className: "muted" }));
}

function create() {
  const box = el("div");
  $ = build(box, MARKUP);
  form = $("screen-form");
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
    say($("screen-msg"), "Screening…");
    try {
      const r = await api("/screener", send("POST", { lists, setups: f.getAll("setups"), uptrend: f.has("uptrend"), sectors: f.get("sector") ? [f.get("sector")] : [], ranges }));
      last = { ...r, ranges };
      const notes = [`${r.rows.length} match${r.rows.length === 1 ? "" : "es"} from ${r.downloaded - r.stale} of ${r.universe} stocks with current data.`];
      if (r.downloaded < r.universe) notes.push(`${r.universe - r.downloaded} not downloaded yet.`);
      if (r.stale) notes.push(`${r.stale} skipped because their prices are out of date; download the latest data.`);
      if (r.excluded_na) notes.push(`${r.excluded_na} left out because a filtered value is N/A.`);
      if (r.missing_fundamentals) notes.push(`${r.missing_fundamentals} have no fundamentals downloaded.`);
      say($("screen-msg"), notes.join(" ")); drawResults();
    } catch (err) { say($("screen-msg"), err.message, true); $("screen-table").replaceChildren(); }
  };
  return box;
}

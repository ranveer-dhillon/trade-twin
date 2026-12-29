import { api, send } from "../core/api.js";
import { build, el, say } from "../core/dom.js";
import { SETUP, compact, fmt, num, price } from "../core/format.js";
import { button, change, check, dataTable, dialog, emptyState, errorState, field, icon as glyph, input, loading, menu, notice,
  pageHeader, progressBar, segmented, select, statusBadge, tabs, toast } from "../core/ui.js";

export const title = "Scanner";
export const nav = "Scanner";
export const group = "Research";
export const icon = "scan";
export const styles = true;

const PAGE = 50;
const OPS = { ">=": "≥", "<=": "≤" };
const SORTS = [["score", "Score"], ["rs", "Relative strength"], ["change_1d", "Change, 1 day"], ["distance", "Nearest to level"], ["symbol", "Ticker"]];
const PARTS = [["rs", "Relative strength", 40], ["distance", "Distance to level", 25], ["trend", "Trend", 20], ["volume", "Volume", 15]];
const MARKUP = `
<div id="head"></div>
<div id="view-tabs"></div>
<div id="setups-view">
  <div id="screen-state"></div>
  <details class="panel" id="data-box"><summary>Data download</summary>
    <div class="toolbar"><button id="scan-btn" type="button">Download latest data</button><button id="scan-stop" type="button" hidden>Stop</button></div>
    <div id="scan-bar" hidden></div>
    <p id="scan-msg" role="status" class="small"></p>
    <p class="muted small">The scanner reads downloaded data only, for the lists ticked under Filters. The first full download takes roughly 15 minutes for both lists.</p>
  </details>
  <div class="toolbar" id="saved"></div>
  <form id="screen-form">
    <details class="panel" id="filter-box"><summary>Filters</summary>
      <span class="checks" id="scan-lists"></span>
      <span class="checks" id="setup-checks"></span>
      <p class="muted small">With no setup ticked, every stock is listed.</p>
      <div class="toolbar"><div class="field"><label for="sector">Sector</label><select id="sector" name="sector"><option value="">All sectors</option></select></div></div>
      <div id="ranges-technical" class="ranges"></div>
      <p class="muted small">Prices and market cap are in each stock's own currency. Value traded is converted to CAD.</p>
      <details><summary>Fundamental filters</summary><div id="ranges-fundamental" class="ranges"></div></details>
    </details>
    <div class="toolbar"><button class="btn-primary">Run scan</button><button type="button" id="clear">Clear filters</button></div>
  </form>
  <div id="screen-msg" role="status"></div>
  <details class="section"><summary>How the ranking and setups work</summary>
    <p class="small" id="score-note"></p>
    <ul class="small">
      <li><b>Uptrend:</b> close above the 200-day average, 50-day above 200-day, and the 50-day higher than 20 sessions ago.</li>
      <li><b>Pullback:</b> in an uptrend, at least 1.5 ATR below the 20-day high, no more than 0.5 ATR above the 20-day average, still at or above the 50-day average, RSI 35 to 60.</li>
      <li><b>Breakout:</b> close above the highest high of the previous 50 sessions and the 50-day average, in the upper half of the day's range, on volume at least your multiple (Settings) of the previous 20-day average.</li>
      <li>Only completed sessions count. Early closes and holiday weeks have thin volume, so breakouts are often missed then. These rules find candidates and are not recommendations.</li>
    </ul>
  </details>
  <div id="results"></div>
</div>
<div id="rs-view" hidden></div>`;

// Kept between visits, so results, filters, open rows and ticks survive leaving the page.
let dom = null, $, form, bar, ctx = null, options = null, polling = null, visible = false;
let last = null, order = "score", shown = PAGE, earnings = {}, filters = [], filterId = null, run = 0, restored = false;
const open = new Set(), ticked = new Set();
let rsState = { market: "US", window: "63", sector: "" };

export async function mount(root, { query }, context) {
  ctx = context;
  dom ??= create();
  root.append(dom);
  visible = true;
  showView(query.view === "rs" ? "rs" : "setups");
  await load(query);
}

export function unmount() { visible = false; clearTimeout(polling); }

function showView(view) {
  $("view-tabs").firstChild.set(view);
  $("setups-view").hidden = view !== "setups";
  $("rs-view").hidden = view !== "rs";
}

/* ---------- query <-> form ---------- */
const boxes = (id) => [...dom.querySelectorAll(`#${id} input`)];
function readForm() {
  const ranges = {};
  form.querySelectorAll(".range input").forEach((i) => {
    if (i.value === "") return;
    const [key, side] = i.name.split("."); (ranges[key] ??= {})[side] = +i.value * +i.dataset.scale;
  });
  const sector = form.elements.sector.value;
  return { lists: boxes("scan-lists").filter((c) => c.checked).map((c) => c.value),
    setups: boxes("setup-checks").filter((c) => c.checked && c.name === "setups").map((c) => c.value),
    nearly: form.elements.nearly.checked, hide_stale: form.elements.hide_stale.checked,
    uptrend: form.elements.uptrend.checked, sectors: sector ? [sector] : [], ranges };
}

function writeForm(q) {
  boxes("scan-lists").forEach((c) => c.checked = q.lists?.includes(c.value));
  boxes("setup-checks").forEach((c) => c.checked = c.name === "setups" ? !!q.setups?.includes(c.value) : !!q[c.name]);
  form.elements.sector.value = q.sectors?.[0] ?? "";
  form.querySelectorAll(".range input").forEach((i) => {
    const [key, side] = i.name.split("."), v = q.ranges?.[key]?.[side];
    i.value = v == null ? "" : v / +i.dataset.scale;
  });
}

let defaults = null;

async function load(query) {
  if (!options) {
    $("screen-state").replaceChildren(loading("Loading scanner", 2));
    try {
      const [o, settings, saved] = await Promise.all([ctx.api("/screener"), ctx.api("/settings"), ctx.api("/ui/scanner")]);
      if (options) return;
      options = o;
      $("scan-lists").replaceChildren(...[...o.lists, { key: "watchlist", label: "My watchlists" }]
        .map((l) => check(l.count ? `${l.label} (${l.count})` : l.label, { value: l.key })));
      form.elements.sector.append(...o.sectors.map((s) => el("option", s, { value: s })));
      for (const f of o.fields) {
        const unit = { "%": " (%)", money: " (millions)" }[f.unit] ?? "", scale = f.unit === "money" ? 1e6 : 1;
        const row = el("div", "", { className: "range" }); row.append(el("span", f.label + unit));
        for (const side of ["min", "max"]) {
          const i = input({ type: "number", step: "any", placeholder: side, name: `${f.key}.${side}` });
          i.dataset.scale = scale; i.setAttribute("aria-label", `${f.label}${unit}, ${side}`); row.append(i);
        }
        $(f.group === "Technical" ? "ranges-technical" : "ranges-fundamental").append(row);
      }
      defaults = { lists: [...o.lists.filter((l) => settings.markets.includes(l.market)).map((l) => l.key), "watchlist"],
        setups: settings.setups.length ? settings.setups : ["pullback", "breakout"] };
      writeForm(saved.value?.query ?? defaults);
      filterId = saved.value?.filterId ?? null;
      order = saved.value?.order ?? "score";
      $("screen-state").replaceChildren();
    } catch (e) {
      options = null;
      if (e.message) $("screen-state").replaceChildren(errorState(e.message, { onRetry: () => load(query) }));
      return;
    }
  }
  // A link from the sector page: that sector, its market, every stock.
  if (query.sector || query.market || query.setup) {
    const market = options.lists.find((l) => l.market === query.market);
    writeForm({ lists: market ? [market.key] : defaults.lists, sectors: query.sector ? [query.sector] : [],
      setups: query.setup ? [query.setup] : [] });
    filterId = null; last = null; shown = PAGE;
    history.replaceState(null, "", ctx.href("screener"));
  }
  if (query.view === "rs") drawStrength();
  pollScan();
  loadFilters();
  if (last) draw();
  await scan({ quiet: !!last });
}

/* ---------- running ---------- */
function remember() {
  api("/ui/scanner", send("PUT", { value: { query: readForm(), filterId, order } })).catch((e) => console.warn(e.message));
}

async function scan({ quiet = false } = {}) {
  const query = readForm(), id = ++run;
  if (!query.lists.length) { say($("screen-msg"), "Tick at least one list under Filters.", true); $("results").replaceChildren(); return; }
  if (!quiet) { say($("screen-msg"), ""); $("results").replaceChildren(loading("Scanning downloaded data", 6)); }
  try {
    const r = await ctx.api("/scanner", { ...send("POST", query), timeout: 90000 });
    if (id !== run) return;
    last = { ...r, query };
    draw();
    loadEarnings(id);
  } catch (e) {
    if (id === run && e.message) $("results").replaceChildren(errorState(e.message, { title: "The scan did not run", onRetry: () => scan() }));
  }
}

async function loadEarnings(id) {
  const symbols = last.rows.map((r) => r.symbol), found = {};
  try {
    for (let i = 0; i < symbols.length; i += 500)
      Object.assign(found, await ctx.api("/earnings?symbols=" + encodeURIComponent(symbols.slice(i, i + 500).join(","))));
  } catch { return; }  // no earnings source: the rows simply omit it
  if (id === run) { earnings = found; draw(); }
}

async function pollScan() {
  clearTimeout(polling);
  let s;
  try { s = await ctx.api("/scan"); } catch (e) { if (e.message) say($("scan-msg"), e.message, true); return; }
  const was = !$("scan-bar").hidden;
  $("scan-btn").disabled = s.running; $("scan-stop").hidden = !s.running;
  $("scan-bar").hidden = !s.running; bar.set(s.done, s.total, `${s.done} of ${s.total}`);
  const failed = s.failed.length ? ` ${s.failed.length} had problems: ${s.failed.slice(0, 8).map((f) => f.symbol).join(", ")}${s.failed.length > 8 ? " and more" : ""}.` : "";
  if (s.running) {
    $("data-box").open = true;
    say($("scan-msg"), `${s.done} of ${s.total}, now ${s.current ?? "starting"}.${failed}`);
    if (visible) polling = setTimeout(pollScan, 1500);
  } else {
    if (s.message) say($("scan-msg"), `${s.message} ${s.done} of ${s.total} processed.${failed}`);
    if (was && visible) scan({ quiet: true });
  }
}

/* ---------- results ---------- */
function sorted() {
  const tier = (r) => r.matches.length ? 0 : r.near.length ? 1 : 2;
  const by = {
    score: (a, b) => tier(a) - tier(b) || b.score - a.score,
    rs: (a, b) => (b.rs_rank ?? -1) - (a.rs_rank ?? -1),
    change_1d: (a, b) => (b.change_1d ?? -1e9) - (a.change_1d ?? -1e9),
    distance: (a, b) => Math.abs(a.distance_atr ?? 1e9) - Math.abs(b.distance_atr ?? 1e9),
    symbol: () => 0,
  }[order];
  return [...last.rows].sort((a, b) => by(a, b) || a.symbol.localeCompare(b.symbol));
}

const tag = (text, kind = "") => el("span", text, { className: `tag ${kind}`.trim() });
const setupText = (r) => [...r.matches.map((m) => tag(SETUP[m.setup], "hit")),
  ...r.near.map((n) => tag(`Nearly ${SETUP[n.setup].toLowerCase()}`, "near"))];
const figure = (label, value, cls = "") => {
  const box = el("span", "", { className: `figure ${cls}`.trim() });
  box.append(el("small", label), value instanceof Node ? value : el("b", value));
  return box;
};
const earningsText = (e) => e?.next ? `${e.next}${e.estimated ? " est." : ""}` : "N/A";

const unitText = (v, unit) => v == null ? "N/A" : unit === "price" ? num(v, v < 1 ? 4 : 2) : unit === "x" ? `${num(v)}x` : num(v, 1);

function ruleList(rules) {
  const list = el("ul", "", { className: "rules" });
  for (const r of rules) {
    const item = el("li", "", { className: r.ok ? "pass" : "fail" }), mark = el("span", "", { className: "mark" });
    mark.append(glyph(r.ok ? "check" : "x"), r.ok ? "Pass" : r.ok === false ? "Fail" : "N/A");
    item.append(mark, el("span", r.label), el("b", `${unitText(r.value, r.unit)} ${OPS[r.op] ?? r.op} ${unitText(r.threshold, r.unit)}`));
    list.append(item);
  }
  return list;
}

function addMenu(symbols, label = "Add to watchlist") {
  const node = button(label, { icon: "plus", onClick: async () => {
    let lists;
    try { lists = await ctx.api("/watchlists"); } catch (e) { return toast(e.message, { tone: "error" }); }
    if (!lists.length) return toast("Create a watchlist first.", { tone: "error" });
    const chooser = select(lists.map((w) => ({ value: w.id, label: w.name })), lists[0].id);
    dialog({ title: label, body: field("Watchlist", chooser), actions: [{ label: "Cancel" }, { label: "Add", variant: "primary", onSelect: async () => {
      try {
        const r = await ctx.api(`/watchlists/${chooser.value}/items`, send("POST", { symbols: symbols(), check: false }));
        toast(`Added ${r.added.length}. ${r.existing.length ? `${r.existing.length} already on the list.` : ""}`);
        ctx.bus.emit("watchlist:changed", {});
      } catch (e) { toast(e.message, { tone: "error" }); }
    } }] });
  } });
  return node;
}

function details(r) {
  const box = el("div", "", { className: "detail" }), setup = r.score_setup;
  for (const m of r.matches) box.append(el("h3", `${SETUP[m.setup]}: all rules pass`), ruleList(m.rules));
  for (const n of r.near) box.append(el("h3", `Nearly ${SETUP[n.setup].toLowerCase()}: one rule short (${n.rule.label.toLowerCase()})`), ruleList(n.rules));
  if (!r.matches.length && !r.near.length) box.append(el("p", "No setup matched. Tick Include nearly to see stocks one rule short.", { className: "muted small" }));

  const parts = el("ul", "", { className: "parts" });
  for (const [key, label, weight] of PARTS) {
    const value = r.components[key], li = el("li");
    li.append(el("span", `${label} (${weight}%)`), el("b", value == null ? "N/A, counts 0" : num(value, 0)));
    parts.append(li);
  }
  box.append(el("h3", `Score ${num(r.score, 1)}, measured as ${SETUP[setup].toLowerCase()}`), parts);

  const facts = el("dl", "", { className: "facts" });
  const add = (label, value) => { const d = el("div"); d.append(el("dt", label), el("dd")); d.lastChild.append(value); facts.append(d); };
  add(`Distance from ${setup === "breakout" ? "50-session high" : "50-day average"}`, r.distance_atr == null ? "N/A" : `${r.distance_atr > 0 ? "+" : ""}${num(r.distance_atr)} ATR`);
  for (const w of ["20", "63", "126"]) add(`${w} sessions`, change(r.rs[w], { digits: 1 }));
  add("Relative strength", r.rs_rank == null ? `N/A: ${r.rs_reason}` : `${num(r.rs_rank, 0)} of 100 in ${r.market}`);
  add("RSI 14", fmt(r.rsi, "n"));
  add("Volume ÷ 20-day average", fmt(r.rel_volume, "x"));
  add("Value traded per day", r.dollar_volume_cad == null ? "N/A" : `${compact(r.dollar_volume_cad)} CAD`);
  add("From 52-week high", fmt(r.from_high, "%"));
  for (const key of Object.keys(last.query.ranges)) {
    if (["close", "rsi", "rel_volume", "from_high", "dollar_volume", "change_1d"].includes(key)) continue;
    const f = options.fields.find((x) => x.key === key);
    add(f.label, f.unit === "money" ? `${compact(r[key])} ${r.currency ?? ""}` : fmt(r[key], f.unit));
  }
  add("Sector", r.sector ?? "N/A");
  if (earnings[r.symbol] !== undefined) add("Next earnings", earningsText(earnings[r.symbol]));
  add("Close of", r.as_of);
  box.append(facts);

  const links = el("div", "", { className: "toolbar" });
  const to = (page, label, arg, query) => ctx.pages.has(page) && links.append(button(label, { href: ctx.href(page, arg, query) }));
  to("chart", "Chart", r.symbol);
  to("plans", "Plan trade", null, { new: r.symbol, entry: r.close, setup: r.matches[0]?.setup });
  to("research", "Research", r.symbol);
  to("alerts", "Set alert", null, { new: r.symbol, price: r.close });
  to("backtest", "Backtest", null, { symbol: r.symbol, setup });
  links.append(addMenu(() => [r.symbol]));
  box.append(links);
  return box;
}

function card(r) {
  const li = el("li", "", { className: "hit-row" });
  const pick = check("", { checked: ticked.has(r.symbol) });
  pick.firstChild.setAttribute("aria-label", `Select ${r.symbol}`);
  pick.firstChild.onchange = (e) => { e.target.checked ? ticked.add(r.symbol) : ticked.delete(r.symbol); drawSelection(); };
  const d = el("details"), summary = el("summary");
  const name = el("span", "", { className: "who" });
  const ticker = el("b", r.symbol);
  ticker.append(glyph("chevron", "why"));
  name.append(ticker, el("small", r.name ?? ""));
  const tags = el("span", "", { className: "tags" });
  tags.append(...setupText(r));
  if (r.status === "stale") tags.append(statusBadge("stale", `Stale, ${r.as_of}`));
  if (r.early_close) tags.append(tag("Early close: thin volume", "warn"));
  if (r.short_week) tags.append(tag("Holiday week: thin volume", "warn"));
  const figures = el("span", "", { className: "figures" });
  figures.append(figure("Score", num(r.score, 1)), figure(`Price ${r.currency ?? ""}`, price(r.close)),
    figure("1 day", change(r.change_1d, { digits: 1 })), figure("Rel. strength", r.rs_rank == null ? "N/A" : num(r.rs_rank, 0)));
  if (earnings[r.symbol] !== undefined) figures.append(figure("Earnings", earningsText(earnings[r.symbol])));
  summary.append(name, tags, figures);
  d.append(summary);
  const fill = () => { if (d.children.length === 1) d.append(details(r)); };
  if (open.has(r.symbol)) { fill(); d.open = true; }
  d.ontoggle = () => { d.open ? (open.add(r.symbol), fill()) : open.delete(r.symbol); };
  li.append(pick, d);
  return li;
}

let selectionBar = null;
function drawSelection() {
  if (!selectionBar) return;
  const symbols = [...ticked];
  selectionBar.hidden = !symbols.length;
  const items = [el("span", `${symbols.length} selected`, { className: "small" })];
  if (ctx.pages.has("compare")) items.push(button("Compare", { disabled: symbols.length > 6, onClick: () => ctx.navigate("compare", null, { symbols: symbols.join(",") }) }));
  if (ctx.pages.has("grid")) items.push(button("Open in grid", { disabled: symbols.length > 4, onClick: async () => {
    try {
      const saved = (await ctx.api("/ui/grid")).value ?? {};
      await api("/ui/grid", send("PUT", { value: { tf: "1d", range: "6M", ...saved, symbols, count: symbols.length > 2 ? 4 : 2 } }));
      ctx.navigate("grid");
    } catch (e) { toast(e.message, { tone: "error" }); }
  } }));
  items.push(addMenu(() => symbols), button("Clear", { variant: "quiet", onClick: () => { ticked.clear(); draw(); } }));
  if (symbols.length > 4) items.push(el("span", "Grid takes 4 tickers, Compare takes 6.", { className: "muted small" }));
  selectionBar.replaceChildren(...items);
}

function draw() {
  const r = last;
  $("score-note").textContent = r.score_note;
  const notes = [r.query.setups.length
    ? `${r.matched} match${r.matched === 1 ? "" : "es"}${r.query.nearly ? ` and ${r.nearly} one rule short` : ""}, from ${r.downloaded} of ${r.universe} stocks downloaded.`
    : `${r.rows.length} stocks listed (${r.matched} match a setup), from ${r.downloaded} of ${r.universe} downloaded.`];
  if (r.downloaded < r.universe) notes.push(`${r.universe - r.downloaded} not downloaded yet: open Data download.`);
  if (r.excluded_non_equity || r.excluded_inactive) notes.push(`Left out: ${r.excluded_non_equity} indexes or ETFs, ${r.excluded_inactive} with no recent prices.`);
  if (r.excluded_na) notes.push(`${r.excluded_na} left out because a filtered value is N/A.`);
  if (r.missing_fundamentals) notes.push(`${r.missing_fundamentals} have no fundamentals downloaded.`);
  say($("screen-msg"), notes.join(" "));
  const asOf = el("p", `Closes of ${Object.entries(r.rs_dates).map(([m, d]) => `${m} ${d}`).join(", ") || "N/A"}. Last completed session: ${Object.entries(r.expected).map(([m, d]) => `${m} ${d}`).join(", ")}.`, { className: "muted small" });
  const out = [asOf];
  if (r.stale) out.push(notice(`${r.stale} stocks are missing the latest close${r.query.hide_stale ? " and are hidden" : "; they are flagged and judged on their last session"}. Use Data download to update.`, { tone: "warn" }));
  if (!r.rows.length) {
    out.push(emptyState(r.downloaded ? "No matches. Loosen a filter, tick Include nearly, or add a list." : "Nothing is downloaded for these lists. Open Data download above.", { title: "No results" }));
    return $("results").replaceChildren(...out);
  }
  const sortBox = select(SORTS.map(([value, label]) => ({ value, label })), order, { onchange: (e) => { order = e.target.value; shown = PAGE; remember(); draw(); $("results").querySelector("select").focus(); } });
  const tools = el("div", "", { className: "toolbar" });
  tools.append(field("Sort by", sortBox));
  selectionBar = el("div", "", { className: "toolbar selection" });
  const list = el("ul", "", { className: "hits" });
  list.append(...sorted().slice(0, shown).map(card));
  out.push(tools, selectionBar, list);
  if (r.rows.length > shown) out.push(button(`Show ${Math.min(PAGE, r.rows.length - shown)} more of ${r.rows.length}`, { onClick: () => { shown += PAGE; draw(); } }));
  $("results").replaceChildren(...out);
  drawSelection();
}

/* ---------- saved filters ---------- */
async function loadFilters() {
  try { filters = await ctx.api("/filters"); } catch (e) {
    if (e.message) $("saved").replaceChildren(errorState(e.message, { onRetry: loadFilters }));
    return;
  }
  drawFilters();
}

function drawFilters() {
  if (!filters.some((f) => f.id === filterId)) filterId = null;
  const chosen = filters.find((f) => f.id === filterId);
  const chooser = select([{ value: "", label: filters.length ? "Not saved" : "None saved yet" }, ...filters.map((f) => ({ value: f.id, label: f.name }))], filterId ?? "", { onchange: (e) => {
    filterId = +e.target.value || null;
    const f = filters.find((x) => x.id === filterId);
    if (f) { writeForm({ setups: [], ...f.query }); shown = PAGE; open.clear(); scan(); }
    remember(); drawFilters();
  } });
  const actions = menu("Saved filter actions", [
    { label: "Save as new", onSelect: () => askName("Save filter", "", (name) => ctx.api("/filters", send("POST", { name, query: readForm() })).then((r) => r.id)) },
    ...(chosen ? [
      { label: "Overwrite with current filters", onSelect: () => alterFilter(() => ctx.api(`/filters/${chosen.id}`, send("PUT", { query: readForm() })), `${chosen.name} saved.`) },
      { label: "Rename", onSelect: () => askName("Rename filter", chosen.name, (name) => ctx.api(`/filters/${chosen.id}`, send("PUT", { name })).then(() => chosen.id)) },
      { label: "Delete", confirm: `Delete the filter ${chosen.name}?`, onSelect: () => alterFilter(() => ctx.api(`/filters/${chosen.id}`, { method: "DELETE" }), "Filter deleted.") },
    ] : []),
  ]);
  $("saved").replaceChildren(field("Saved filter", chooser, { className: "grow" }), actions);
}

async function alterFilter(action, done) {
  try { await action(); toast(done); } catch (e) { toast(e.message, { tone: "error" }); }
  await loadFilters();
  remember();
}

function askName(heading, value, save) {
  const box = input({ value, maxLength: 60 }), named = field("Name", box);
  const submit = async () => {
    try { filterId = await save(box.value); } catch (e) { named.setError(e.message); return false; }
    toast("Filter saved.");
    await loadFilters(); remember();
  };
  const d = dialog({ title: heading, body: named, actions: [{ label: "Cancel" }, { label: "Save", variant: "primary", onSelect: submit }] });
  box.onkeydown = async (e) => { if (e.key === "Enter") { e.preventDefault(); if (await submit() !== false) d.close(); } };
  box.focus();
}

/* ---------- relative strength ---------- */
let rsRun = 0;
function drawStrength() {
  const view = $("rs-view"), body = el("div");
  const tools = el("div", "", { className: "toolbar" });
  const sector = select([{ value: "", label: "All sectors" }, ...options.sectors], rsState.sector, { onchange: (e) => { rsState.sector = e.target.value; load(); } });
  tools.append(segmented(["US", "TSX"], rsState.market, (v) => { rsState.market = v; load(); }, { label: "Market" }),
    segmented([{ value: "20", label: "20 sessions" }, { value: "63", label: "63" }, { value: "126", label: "126" }], rsState.window, (v) => { rsState.window = v; load(); }, { label: "Window" }),
    field("Sector", sector));
  view.replaceChildren(tools, body);
  async function load() {
    const id = ++rsRun;
    body.replaceChildren(loading("Ranking", 8));
    const q = new URLSearchParams({ market: rsState.market, window: rsState.window, limit: 1000 });
    if (rsState.sector) q.set("sector", rsState.sector);
    let r;
    try { r = await ctx.api("/relative-strength?" + q, { timeout: 90000 }); } catch (e) {
      if (id === rsRun && e.message) body.replaceChildren(errorState(e.message, { onRetry: load }));
      return;
    }
    if (id !== rsRun) return;
    const b = r.benchmark, head = el("p", "", { className: "small" });
    head.append(`${r.ranked} stocks ranked on price change over ${r.window} sessions to ${r.as_of ?? "N/A"} (dividends excluded). ${b.name}: `, change(b.return_pct),
      `. Rank is the percentile among all downloaded ${r.market} stocks.${r.missing ? ` ${r.missing} left out: no close on those dates.` : ""}`);
    const out = [head];
    if (r.as_of && r.as_of < r.expected_session) out.push(notice(`The latest completed session is ${r.expected_session}. Download the latest data to update.`, { tone: "warn" }));
    if (b.reason) {
      const n = notice(`Comparison with ${b.name} is N/A: ${b.reason}.`, { tone: "info" });
      n.append(button(`Load ${b.name}`, { onClick: async (e) => {
        e.target.disabled = true;
        try { await ctx.api(`/chart/${encodeURIComponent(b.symbol)}`); load(); }
        catch (err) { e.target.disabled = false; toast(err.message, { tone: "error" }); }
      } }));
      out.push(n);
    }
    out.push(dataTable({
      label: "Relative strength", rows: r.items, pageSize: PAGE, key: (i) => i.symbol,
      href: (i) => ctx.href("chart", i.symbol), empty: "Nothing is downloaded for this market. Use Data download on the Setups tab.",
      columns: [
        { key: "symbol", label: "Ticker", cell: (i) => [el("b", i.symbol), el("small", i.name ?? "")], value: (i) => i.symbol },
        { key: "rank", label: "Rank", numeric: true, priority: 1, cell: (i) => i.rank == null ? "N/A" : num(i.rank, 0), value: (i) => i.rank },
        { key: "return_pct", label: "Change", numeric: true, priority: 1, cell: (i) => change(i.return_pct, { digits: 1 }), value: (i) => i.return_pct },
        { key: "excess_pct", label: `vs ${b.name}`, numeric: true, cell: (i) => change(i.excess_pct, { digits: 1 }), value: (i) => i.excess_pct },
        { key: "close", label: "Close", numeric: true, cell: (i) => price(i.close, i.currency), value: (i) => i.close },
        { key: "sector", label: "Sector", priority: 3, cell: (i) => i.sector ?? "N/A", value: (i) => i.sector },
        { key: "status", label: "Data", priority: 3, cell: (i) => statusBadge(i.status), value: (i) => i.status },
      ],
    }));
    body.replaceChildren(...out);
  }
  load();
}

function create() {
  const box = el("div");
  $ = build(box, MARKUP);
  form = $("screen-form");
  $("head").append(pageHeader("Scanner"));
  $("view-tabs").append(tabs([{ value: "setups", label: "Setups" }, { value: "rs", label: "Relative strength" }], "setups", (v) => {
    history.replaceState(null, "", ctx.href("screener", null, v === "rs" ? { view: "rs" } : null));
    showView(v);
    if (v === "rs" && options) drawStrength();
  }, { label: "Scanner views" }));
  bar = progressBar("Download progress");
  $("scan-bar").append(bar);
  $("setup-checks").append(check("Pullback", { name: "setups", value: "pullback" }), check("Breakout", { name: "setups", value: "breakout" }),
    check("Include nearly (one rule short)", { name: "nearly" }), check("Uptrend only", { name: "uptrend" }), check("Hide stale", { name: "hide_stale" }));
  $("scan-btn").onclick = async () => {
    const lists = readForm().lists;
    if (!lists.length) return say($("scan-msg"), "Tick at least one list under Filters.", true);
    try { await ctx.api("/scan", send("POST", { lists })); $("scan-bar").hidden = false; pollScan(); } catch (e) { say($("scan-msg"), e.message, true); }
  };
  $("scan-stop").onclick = () => ctx.api("/scan", { method: "DELETE" }).catch((e) => say($("scan-msg"), e.message, true));
  form.onsubmit = (e) => { e.preventDefault(); shown = PAGE; open.clear(); remember(); scan(); };
  $("clear").onclick = () => { writeForm(defaults); filterId = null; shown = PAGE; open.clear(); remember(); drawFilters(); scan(); };
  return box;
}

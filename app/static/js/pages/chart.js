// Price chart with tabs, timeframes, levels and indicators. Sections under it are panels (see core/registry.js).
import { send } from "../core/api.js";
import { build, el, loadStyle, say } from "../core/dom.js";
import { PROVIDER, compact, num, price, priceDigits } from "../core/format.js";
import { button, check, dataTable, dialog, errorState, field, fullscreen, inlineConfirm, input, loading, menu,
  notice, section, segmented, select, sourceLine, statusBadge, tabs, toast } from "../core/ui.js";
import { picker } from "../charts/picker.js";
import { KIND, LINES, RANGES, defaultShow, drawLegend, drawPrice } from "../charts/price.js";
import { loadState, narrow, saveState } from "../charts/state.js";

export const title = "Chart";
export const nav = "Chart";
export const group = "Research";
export const icon = "chart";
export const styles = true;

const MAX_TABS = 8;
const TOGGLES = [...LINES.map(([k, l]) => [k, l]), ["volume", "Volume"], ["rsi", "RSI"], ["atr", "ATR"], ["trades", "My trades"], ["levels", "Price levels"]];
let leave = () => {};

const MARKUP = `
<h1 class="sr">Chart</h1>
<div id="tabbar" class="tabbar"></div>
<div id="controls" class="toolbar"></div>
<div id="chart-msg" role="status"></div>
<div id="chart-state"></div>
<div id="chart-body" hidden>
  <div id="swipe">
    <div class="quote-head"><h2 id="chart-title"></h2><span id="last-price" class="price"></span><span id="badge"></span></div>
    <div id="stepper" class="stepper"></div>
  </div>
  <div id="actions" class="toolbar actions"></div>
  <div id="provenance"></div>
  <div id="earnings" class="muted small"></div>
  <div id="inactive"></div>
  <div id="chart-wrap" class="chart-wrap">
    <div id="legend" class="legend"></div>
    <div id="chart" class="chart-box price-holder" role="img" tabindex="0" aria-label="Price chart. Arrow keys pan, plus and minus zoom, Home resets. The table below has the same values."></div>
  </div>
  <p id="note" class="muted small"></p>
  <div class="cols">
    <div id="panel-side"></div>
    <div id="levels"></div>
  </div>
  <section class="section"><details><summary>Last 30 bars as a table</summary><div id="table"></div></details></section>
  <div id="panel-below"></div>
</div>`;

export async function mount(root, params, ctx) {
  const $ = build(root, MARKUP);
  const holder = $("chart"), legend = $("legend"), wrap = $("chart-wrap");
  const small = narrow();
  let current = null, drawn = null, levels = [], lists = [], crossPrice = null, loadId = 0, full = null, alive = true;
  const state = await loadState(ctx, "chart", { tabs: [], active: null, tf: "1d", range: "6M", rangeSmall: "3M", show: null, list: null });
  const rangeKey = small ? "rangeSmall" : "range";  // phones remember their own, shorter range
  if (ctx.signal.aborted) return;
  if (params.query.tf === "1w" || params.query.tf === "1d") state.tf = params.query.tf;
  const show = () => ({ ...defaultShow(small), ...state.show });
  const save = () => saveState(ctx, "chart", state);

  /* ---------- controls ---------- */
  // A ticker picked by name or tab gets its own history entry, so Back returns to the one before.
  // Stepping through a list does not: a row of arrow presses would bury the previous page.
  const form = picker(ctx, { onPick: (s) => load(s, { push: true }) });
  form.classList.add("grow");
  const tfSeg = segmented([{ value: "1d", label: "Daily" }, { value: "1w", label: "Weekly" }], state.tf, (v) => {
    state.tf = v; save();
    if (current) load(current.meta.symbol);
  }, { label: "Timeframe" });
  const setRange = (r) => { state[rangeKey] = r; save(); drawn?.setRange(r, state.tf); rangeSegs.forEach((s) => s.set(r)); };
  const rangeSegs = [segmented(RANGES, state[rangeKey], setRange, { label: "Date range" })];
  const indicators = button("Indicators", { onClick: () => {
    dialog({ title: "Show on the chart", body: TOGGLES.map(([key, label]) => {
      const box = check(label, { checked: show()[key] });
      box.querySelector("input").onchange = (e) => { state.show = { ...show(), [key]: e.target.checked }; save(); draw(); };
      return box;
    }), actions: [{ label: "Done", variant: "primary" }] });
  } });
  const expand = button("Full screen", { icon: "expand", onClick: openFull });
  const rangeRow = el("div", "", { className: "ranges" });
  rangeRow.append(rangeSegs[0]);
  $("controls").append(form, tfSeg, rangeRow, indicators, expand);

  /* ---------- tabs ---------- */
  function drawTabs() {
    const bar = $("tabbar"), had = bar.contains(document.activeElement);
    if (!state.tabs.length) return bar.replaceChildren();
    const strip = tabs(state.tabs.map((s) => ({ value: s, label: s })), state.active, (s) => load(s, { push: true }), { label: "Open tickers" });
    bar.replaceChildren(strip);
    if (state.tabs.length > 1 && state.active) {
      bar.append(button(`Close the ${state.active} tab`, { icon: "x", iconOnly: true, variant: "quiet", onClick: closeTab }));
    }
    strip.set(state.active);
    if (had) strip.querySelector("[aria-selected=true]")?.focus();
  }
  function closeTab() {
    const at = state.tabs.indexOf(state.active);
    state.tabs.splice(at, 1);
    load(state.tabs[Math.min(at, state.tabs.length - 1)], { replace: false });
  }
  // A step through the watchlist reuses the open tab; anything else opens its own.
  function remember(symbol, replace) {
    if (!state.tabs.includes(symbol)) {
      const at = state.tabs.indexOf(state.active);
      if (replace && at >= 0) state.tabs[at] = symbol;
      else state.tabs = [...state.tabs, symbol].slice(-MAX_TABS);
    }
    state.active = symbol;
    save();
    drawTabs();
  }

  /* ---------- previous and next in a watchlist ---------- */
  const currentList = () => lists.find((w) => w.id === state.list) ?? lists[0];
  function step(by) {
    const symbols = currentList()?.items.map((i) => i.symbol) ?? [];
    if (!current || !symbols.length) return;
    const at = symbols.indexOf(current.meta.symbol);
    const next = at < 0 ? symbols.at(by > 0 ? 0 : -1) : symbols[(at + by + symbols.length) % symbols.length];
    if (next !== current.meta.symbol) load(next, { replace: true });
  }
  function drawStepper() {
    const box = $("stepper"), list = currentList();
    if (!list || !current) return box.replaceChildren();
    const symbols = list.items.map((i) => i.symbol), at = symbols.indexOf(current.meta.symbol);
    const none = !symbols.length || (symbols.length === 1 && at === 0);
    const chooser = select(lists.map((w) => ({ value: w.id, label: w.name })), list.id, { onchange: (e) => { state.list = +e.target.value; save(); drawStepper(); } });
    chooser.setAttribute("aria-label", "Watchlist to step through");
    box.replaceChildren(
      button("Previous ticker", { icon: "chevron", iconOnly: true, className: "prev", disabled: none, onClick: () => step(-1) }),
      chooser,
      el("span", at >= 0 ? `${at + 1} of ${symbols.length}` : `${symbols.length} tickers`, { className: "muted small" }),
      button("Next ticker", { icon: "chevron", iconOnly: true, className: "next", disabled: none, onClick: () => step(1) }));
  }
  let touch = null;
  // Dragging the chart itself pans it, so the heading and the figures line are where a swipe changes ticker.
  for (const area of [$("swipe"), legend]) {
  area.addEventListener("touchstart", (e) => { touch = e.touches.length === 1 && !e.target.closest("select") ? e.touches[0] : null; }, { passive: true });
  area.addEventListener("touchend", (e) => {
    if (!touch) return;
    const dx = e.changedTouches[0].clientX - touch.clientX, dy = e.changedTouches[0].clientY - touch.clientY;
    touch = null;
    if (Math.abs(dx) > 60 && Math.abs(dx) > 2 * Math.abs(dy)) step(dx < 0 ? 1 : -1);
  }, { passive: true });
  }

  /* ---------- actions ---------- */
  async function loadLists() {
    try { lists = await ctx.api("/watchlists"); } catch { lists = []; }
  }
  async function toggleList(list, symbol, on) {
    try {
      if (!list) await ctx.api("/watchlist", send("POST", { symbol }));
      else if (on) await ctx.api(`/watchlists/${list.id}/items/${encodeURIComponent(symbol)}`, { method: "DELETE" });
      else {
        const r = await ctx.api(`/watchlists/${list.id}/items`, send("POST", { symbols: [symbol] }));
        if (r.rejected.length) return say($("chart-msg"), r.rejected[0].reason, true);
      }
      toast(`${symbol} ${on ? "removed from" : "added to"} ${list?.name ?? "the watchlist"}.`);
      ctx.bus.emit("watchlist:changed", { symbol });
    } catch (e) { say($("chart-msg"), e.message, true); }
  }
  function drawActions() {
    const symbol = current.meta.symbol, last = current.bars.at(-1).close;
    const holds = (w) => w.items.some((i) => i.symbol === symbol);
    const on = lists.some(holds);
    const label = on ? "On watchlist" : "Add to watchlist";
    const watch = lists.length > 1
      ? menu(label, () => lists.map((w) => ({ label: w.name, checked: holds(w), onSelect: () => toggleList(w, symbol, holds(w)) })), { icon: "star", iconOnly: false, variant: "default" })
      : button(label, { icon: "star", pressed: on, onClick: () => toggleList(lists[0], symbol, on) });
    watch.id = "watch";
    const link = (page, text, to) => ctx.pages.has(page) && button(text, { href: to });
    $("actions").replaceChildren(...[watch, button("Add level", { icon: "plus", onClick: addLevel }),
      !symbol.startsWith("^") && link("plans", "Plan a trade", ctx.href("plans", null, { new: symbol, entry: last })),
      link("alerts", "Set alert", ctx.href("alerts", null, { new: symbol, price: last })),
      link("research", "Research", ctx.href("research", symbol)),
      link("replay", "Replay", ctx.href("replay", symbol))].filter(Boolean));
    if (current.meta.tradingview_url) {
      const tv = button("TradingView", { icon: "external", variant: "quiet", href: current.meta.tradingview_url });
      tv.target = "_blank"; tv.rel = "noopener noreferrer";
      $("actions").append(tv);
    }
  }
  const offWatch = ctx.bus.on("watchlist:changed", async () => { await loadLists(); if (alive && current) { drawActions(); drawStepper(); } });

  async function drawEarnings(symbol) {
    $("earnings").textContent = "";
    let e;
    try { e = (await ctx.api("/earnings?symbols=" + encodeURIComponent(symbol)))[symbol]; } catch { return; }
    if (current?.meta.symbol !== symbol || !e) return;
    $("earnings").textContent = [e.next && `Next earnings ${e.next}${e.estimated ? " (estimated)" : ""}`,
      e.last && `last reported ${e.last}`].filter(Boolean).join(" · ");
  }

  /* ---------- price levels ---------- */
  const levelTable = dataTable({
    label: "Price levels", key: (l) => l.id, empty: "No saved levels. Use Add level to draw one on the chart.",
    columns: [
      { key: "price", label: "Price", cell: (l) => el("b", num(l.price, priceDigits(l.price))), value: (l) => l.price },
      { key: "kind", label: "Kind", priority: 1, cell: (l) => KIND[l.kind] },
      { key: "label", label: "Label", cell: (l) => l.label || "None" },
      { key: "remove", label: "", numeric: true, sortable: false, cell: (l) => inlineConfirm("Delete", () => removeLevel(l), { ariaLabel: `Delete level ${l.price}` }) }],
  });
  $("levels").append(section("Price levels", {}, levelTable));
  async function loadLevels(symbol) {
    try {
      const rows = await ctx.api("/levels/" + encodeURIComponent(symbol));
      if (current?.meta.symbol !== symbol) return;
      levels = rows;
      levelTable.setRows(rows);
      draw();
    } catch (e) { say($("chart-msg"), `Price levels could not be loaded. ${e.message}`, true); }
  }
  async function removeLevel(l) {
    const symbol = current.meta.symbol;
    try {
      await ctx.api(`/levels/${encodeURIComponent(symbol)}/${l.id}`, { method: "DELETE" });
      await loadLevels(symbol);
    } catch (e) { say($("chart-msg"), e.message, true); }
  }
  function addLevel() {
    const symbol = current.meta.symbol, last = current.bars.at(-1).close;
    const start = crossPrice ?? last;
    const value = field(`Price (${current.meta.currency ?? (symbol.startsWith("^") ? "points" : "listing currency")})`, input({ type: "number", step: "any", min: 0, inputMode: "decimal", value: start.toFixed(priceDigits(start)) }),
      { hint: crossPrice == null ? "Filled with the last close. Tap or point at the chart first to use that price." : "Filled from where you last pointed on the chart." });
    const kind = field("Kind", select(Object.entries(KIND).map(([v, l]) => ({ value: v, label: l })), "note"));
    const label = field("Label (optional)", input({ maxLength: 40 }));
    dialog({ title: `Add a level to ${symbol}`, body: [value, kind, label], actions: [{ label: "Cancel" }, { label: "Save", variant: "primary", onSelect: async () => {
      const number = +value.querySelector("input").value;
      if (!(number > 0)) { value.setError("Enter a price above zero."); return false; }
      try {
        await ctx.api("/levels/" + encodeURIComponent(symbol), send("POST", { price: number, kind: kind.querySelector("select").value, label: label.querySelector("input").value }));
      } catch (e) { value.setError(e.message); return false; }
      loadLevels(symbol);
    } }] });
  }

  /* ---------- chart ---------- */
  const bars = dataTable({
    label: "Last 30 bars", key: (b) => b.time,
    columns: [{ key: "time", label: "Date", cell: (b) => b.time, sortable: false },
      ...[["open", "Open", 3], ["high", "High", 3], ["low", "Low", 3], ["close", "Close", 1], ["sma20", "20 average", 3], ["sma50", "50 average", 3], ["sma200", "200 average", 3]]
        .map(([key, label, priority]) => ({ key, label, priority, numeric: true, sortable: false, cell: (b) => num(b[key], priceDigits(b.close)) })),
      { key: "volume", label: "Volume", numeric: true, sortable: false, cell: (b) => compact(b.volume) },
      { key: "rsi14", label: "RSI", numeric: true, sortable: false, cell: (b) => num(b.rsi14, 1) },
      { key: "atr14", label: "ATR", numeric: true, sortable: false, cell: (b) => num(b.atr14, priceDigits(b.close)) }],
  });
  $("table").append(bars);

  function draw() {
    drawn?.remove(); drawn = null;
    if (!current?.bars.length) return;
    const s = show(), panes = [s.volume, s.rsi, s.atr].filter(Boolean).length;
    holder.style.height = (narrow() ? 300 + 75 * panes : Math.max(440, Math.min(720, innerHeight - 300))) + "px";
    drawn = drawPrice(holder, { ...current, levels, show: s, onMove: (bar, p, candles) => {
      if (p.point && p.paneIndex === 0) crossPrice = candles.coordinateToPrice(p.point.y);
      drawLegend(legend, bar ?? current.bars.at(-1), s, state.tf, drawn?.trades);
    } });
    drawLegend(legend, current.bars.at(-1), s, state.tf, drawn.trades);
    drawn.setRange(state[rangeKey], state.tf);
  }

  holder.addEventListener("keydown", (e) => {
    if (!drawn) return;
    const scale = drawn.chart.timeScale(), view = scale.getVisibleLogicalRange();
    const by = e.shiftKey ? 20 : 5;
    if (e.key === "ArrowLeft") scale.setVisibleLogicalRange({ from: view.from - by, to: view.to - by });
    else if (e.key === "ArrowRight") scale.setVisibleLogicalRange({ from: view.from + by, to: view.to + by });
    else if (e.key === "+" || e.key === "=") scale.setVisibleLogicalRange({ from: view.from + (view.to - view.from) * 0.2, to: view.to });
    else if (e.key === "-") scale.setVisibleLogicalRange({ from: view.from - (view.to - view.from) * 0.25, to: view.to });
    else if (e.key === "Home") drawn.setRange(state[rangeKey], state.tf);
    else return;
    e.preventDefault();
  });

  function openFull() {
    if (!current || full) return;
    const range = segmented(RANGES, state[rangeKey], setRange, { label: "Date range" });
    rangeSegs.push(range);
    const row = el("div", "", { className: "toolbar" });
    row.append(button("Previous", { onClick: () => step(-1) }), button("Next", { onClick: () => step(1) }), range);
    const box = el("div", "", { className: "full-chart" });
    box.append(row, wrap);
    full = fullscreen({ title: current.meta.symbol, body: box, onClose: () => {
      full = null;
      rangeSegs.pop();
      $("note").before(wrap);
      if (alive) draw();
    } });
    drawn?.setRange(state[rangeKey], state.tf);
  }

  // A PNG of the chart as drawn, for panels that keep a record of it (the journal).
  const snapshot = () => new Promise((done) => drawn ? drawn.chart.takeScreenshot().toBlob(done, "image/png") : done(null));

  const panels = [];
  for (const [name, panel] of ctx.panels) {
    const box = el("section", "", { id: "panel-" + name, className: "section" });
    $(panel.slot === "side" ? "panel-side" : "panel-below").append(box);
    if (panel.styles) loadStyle(`panels/${name}`);
    try { panels.push([name, panel.create(box, { ctx, snapshot, reload: () => load(current.meta.symbol) })]); }
    catch (e) { console.error(name, e); }
  }

  async function load(symbol, { replace = false, push = false } = {}) {
    const id = ++loadId, tf = state.tf;
    say($("chart-msg"), "");
    $("chart-state").replaceChildren(loading(`Loading ${symbol}`, 2));
    let data;
    try { data = await ctx.api(`/chart/${encodeURIComponent(symbol)}?tf=${tf}`); }
    catch (e) {
      if (id !== loadId) return;
      current = null; drawn?.remove(); drawn = null;
      $("chart-body").hidden = true;  // never leave another ticker's chart under an error
      full?.close();
      $("chart-state").replaceChildren(...(e.message ? [errorState(e.message, { title: `No chart for ${symbol}`, onRetry: () => load(symbol) })] : []));
      return;
    }
    if (id !== loadId || ctx.signal.aborted) return;
    const changed = current?.meta.symbol !== data.meta.symbol;
    current = data;
    const m = data.meta, last = data.bars.at(-1);
    if (changed) { levels = []; crossPrice = null; levelTable.setRows([]); }
    $("chart-state").replaceChildren();
    form.input.value = m.symbol;
    localStorage.setItem("symbol", m.symbol);
    history[push && changed && drawn ? "pushState" : "replaceState"](null, "", ctx.href("chart", m.symbol, tf === "1w" ? { tf } : null));
    remember(m.symbol, replace);
    say($("chart-msg"), m.warning ?? "", !!m.warning);
    $("chart-body").hidden = false;
    $("chart-title").textContent = m.name ? `${m.symbol} · ${m.name}` : m.symbol;
    if (full) full.el.querySelector("h2").textContent = m.symbol;
    $("last-price").textContent = price(last.close, m.currency);
    const delayed = m.session === "pre" ? "Pre-market, bar incomplete" : m.session === "closed" ? "Last bar incomplete" : "Session in progress, may be delayed 15+ min";
    $("badge").replaceChildren(statusBadge(m.status, { current: "Latest close", delayed, stale: `Stale: missing ${m.expected_session} close` }[m.status]));
    $("inactive").replaceChildren(...(m.inactive && !m.warning ? [notice(`No recent trading. ${m.symbol} may be delisted or halted; the last bar is ${m.last_bar}.`)] : []));
    $("provenance").replaceChildren(sourceLine({ source: `${PROVIDER[m.provider] ?? "Yahoo Finance"} (unofficial)`, detail: `last bar ${m.last_bar}`, fetched_at: m.fetched_at }));
    $("note").textContent = `Hollow candle: closed above its open. Prices are adjusted for splits, not dividends.${tf === "1w" ? " Averages, RSI and ATR are worked out on weekly bars." : ""}${tf === "1w" && last.complete === false ? " The newest week is not finished." : ""}`;
    draw(); drawActions(); drawStepper();
    loadLevels(m.symbol); drawEarnings(m.symbol);
    for (const [name, panel] of panels) {
      try { panel.update(data); } catch (e) { console.error(name, e); }
    }
    bars.setRows(data.bars.slice(-30).reverse());
  }

  const offTheme = ctx.bus.on("theme:changed", () => current && draw());
  leave = () => { alive = false; offTheme(); offWatch(); loadId++; drawn?.remove(); drawn = null; };

  await loadLists();
  if (ctx.signal.aborted) return;
  await load(params.arg || state.active || localStorage.getItem("symbol") || "SPY");
}

export function unmount() { leave(); leave = () => {}; }

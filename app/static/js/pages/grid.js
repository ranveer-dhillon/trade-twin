// Two or four charts side by side, with the crosshair matched by date.
import { build, el } from "../core/dom.js";
import { price } from "../core/format.js";
import { button, emptyState, errorState, loading, pageHeader, segmented, select, statusBadge, toast } from "../core/ui.js";
import { picker } from "../charts/picker.js";
import { RANGES, defaultShow, drawLegend, drawPrice } from "../charts/price.js";
import { loadState, narrow, saveState } from "../charts/state.js";

export const title = "Chart grid";
export const nav = "Grid";
export const group = "Research";
export const icon = "grid";
export const styles = true;

const FILLERS = ["SPY", "QQQ", "XIU.TO", "IWM"];
let leave = () => {};

// The Monday of a date's week: exchanges end a week on different days when one is shut.
function monday(day) {
  const d = new Date(day + "T00:00:00Z");
  d.setUTCDate(d.getUTCDate() - (d.getUTCDay() + 6) % 7);
  return d.toISOString().slice(0, 10);
}

const MARKUP = `<div id="head"></div><div id="controls" class="toolbar"></div><p class="muted small" id="about"></p><div id="cells" class="cells"></div>`;

export async function mount(root, params, ctx) {
  const $ = build(root, MARKUP);
  $("head").append(pageHeader("Chart grid"));
  const state = await loadState(ctx, "grid", { count: 2, symbols: [], tf: "1d", range: "6M" });
  const chartState = await loadState(ctx, "chart", { show: null });
  let lists = [];
  try { lists = await ctx.api("/watchlists"); } catch { /* the grid still works without them */ }
  if (ctx.signal.aborted) return;
  if (!state.symbols.length) {
    state.symbols = [...new Set([...(lists[0]?.items ?? []).map((i) => i.symbol), ...FILLERS])].slice(0, 4);
  }
  // Small charts: price, averages, levels and own trades only.
  const show = { ...defaultShow(true), ...chartState.show, volume: false, rsi: false, atr: false };
  const save = () => saveState(ctx, "grid", state);
  let cells = [], active = null, listId = lists[0]?.id;

  const key = (time) => state.tf === "1w" ? monday(time) : time;
  function sync(source, time) {
    for (const cell of cells) {
      if (cell === source || !cell.drawn) continue;
      const bars = cell.data.bars, wanted = key(time);
      let at = bars.length - 1;
      while (at >= 0 && key(bars[at].time) > wanted) at--;
      if (at < 0) {
        cell.drawn.chart.clearCrosshairPosition();
        cell.legend.textContent = `No data as early as ${time}.`;
        continue;
      }
      const bar = bars[at];
      cell.drawn.chart.setCrosshairPosition(bar.close, bar.time, cell.drawn.candles);
      drawLegend(cell.legend, bar, show, state.tf);
      if (key(bar.time) !== wanted) cell.legend.prepend(el("span", `No session ${time}; showing`, { className: "muted" }));
    }
  }
  function release(source) {
    for (const cell of cells) {
      if (cell === source || !cell.drawn) continue;
      cell.drawn.chart.clearCrosshairPosition();
      drawLegend(cell.legend, cell.data.bars.at(-1), show, state.tf);
    }
  }

  function draw(cell) {
    cell.drawn?.remove(); cell.drawn = null;
    if (!cell.data) return;
    cell.drawn = drawPrice(cell.holder, { ...cell.data, levels: cell.levels, show, onMove: (bar, p) => {
      drawLegend(cell.legend, bar ?? cell.data.bars.at(-1), show, state.tf);
      // Only the chart under the pointer drives the others.
      if (active !== cell) return;
      if (p.time) sync(cell, p.time); else release(cell);
    } });
    drawLegend(cell.legend, cell.data.bars.at(-1), show, state.tf);
    cell.drawn.setRange(state.range, state.tf);
  }

  async function load(cell) {
    const symbol = state.symbols[cell.at], id = ++cell.run;
    cell.drawn?.remove(); cell.drawn = null; cell.data = null;
    cell.quote.replaceChildren(); cell.legend.replaceChildren(); cell.message.replaceChildren();
    cell.holder.hidden = true;
    if (!symbol) return cell.message.replaceChildren(emptyState("Enter a ticker for this chart."));
    cell.message.replaceChildren(loading(`Loading ${symbol}`, 3));
    try {
      const [data, levels] = await Promise.all([
        ctx.api(`/chart/${encodeURIComponent(symbol)}?tf=${state.tf}`),
        ctx.api("/levels/" + encodeURIComponent(symbol)).catch(() => [])]);
      if (id !== cell.run || ctx.signal.aborted) return;
      cell.data = data; cell.levels = levels;
      state.symbols[cell.at] = data.meta.symbol;
      cell.form.input.value = data.meta.symbol;
      const m = data.meta, last = data.bars.at(-1);
      const open = el("a", `${m.symbol} ${price(last.close, m.currency)}`, { href: ctx.href("chart", m.symbol), className: "more", title: `Open ${m.name ?? m.symbol} on the chart page` });
      cell.quote.replaceChildren(open, statusBadge(m.status),
        el("span", `last bar ${m.last_bar}${m.inactive ? ", no recent trading" : ""}`, { className: "muted small" }));
      if (m.warning) cell.quote.append(el("span", m.warning, { className: "small" }));
      cell.message.replaceChildren();
      cell.holder.hidden = false;
      draw(cell);
    } catch (e) {
      if (id === cell.run && !ctx.signal.aborted && e.message) cell.message.replaceChildren(errorState(e.message, { title: `No chart for ${symbol}`, onRetry: () => load(cell) }));
    }
  }

  function makeCell(at) {
    const box = el("section", "", { className: "cell panel" });
    const cell = { at, run: 0, box };
    cell.form = picker(ctx, { label: `Ticker for chart ${at + 1}`, value: state.symbols[at] ?? "", submit: "Show", onPick: (s) => { state.symbols[at] = s.toUpperCase(); load(cell).then(save); } });
    cell.quote = el("div", "", { className: "cell-quote" });
    const head = el("div", "", { className: "cell-head" });
    head.append(cell.form, cell.quote);
    cell.legend = el("div", "", { className: "legend" });
    cell.message = el("div");
    cell.holder = el("div", "", { className: "chart-box cell-holder" });
    cell.holder.setAttribute("role", "img");
    cell.holder.setAttribute("aria-label", `Price chart ${at + 1}`);
    const enter = () => { if (active !== cell) release(cell); active = cell; };
    cell.holder.addEventListener("pointerenter", enter);
    cell.holder.addEventListener("pointerdown", enter);
    cell.holder.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") { active = null; release(null); } });
    box.append(head, cell.legend, cell.message, cell.holder);
    return cell;
  }

  function layout() {
    cells.forEach((c) => { c.run++; c.drawn?.remove(); });
    cells = Array.from({ length: state.count }, (_, i) => makeCell(i));
    $("cells").classList.toggle("two", state.count === 2);
    $("cells").replaceChildren(...cells.map((c) => c.box));
    return Promise.all(cells.map(load));
  }

  const count = segmented([{ value: 2, label: "2 charts" }, { value: 4, label: "4 charts" }], state.count, (v) => { state.count = v; layout().then(save); }, { label: "Layout" });
  const tf = segmented([{ value: "1d", label: "Daily" }, { value: "1w", label: "Weekly" }], state.tf, (v) => { state.tf = v; save(); cells.forEach(load); }, { label: "Timeframe" });
  const range = segmented(RANGES, state.range, (v) => { state.range = v; save(); cells.forEach((c) => c.drawn?.setRange(v, state.tf)); }, { label: "Date range" });
  $("controls").append(count, tf, range);
  if (lists.length) {
    const chooser = select(lists.map((w) => ({ value: w.id, label: w.name })), listId, { onchange: (e) => listId = +e.target.value });
    chooser.setAttribute("aria-label", "Watchlist to fill from");
    $("controls").append(chooser, button("Fill from watchlist", { onClick: () => {
      const symbols = lists.find((w) => w.id === listId)?.items.map((i) => i.symbol) ?? [];
      if (!symbols.length) return toast("That watchlist is empty.");
      state.symbols = symbols.slice(0, 4);
      layout().then(save);
    } }));
  }
  $("about").textContent = "Point at or press a chart to line up the same date on the others. Weekly charts are matched by week. Indicator choices come from the chart page.";

  const offTheme = ctx.bus.on("theme:changed", () => cells.forEach(draw));
  leave = () => { offTheme(); cells.forEach((c) => { c.run++; c.drawn?.remove(); c.drawn = null; }); };
  await layout();
}

export function unmount() { leave(); leave = () => {}; }

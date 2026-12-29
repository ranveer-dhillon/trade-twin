// Up to six tickers as percent change from a shared start date.
import { build, css, el } from "../core/dom.js";
import { num, price } from "../core/format.js";
import { change, chartTheme, chip, dataTable, emptyState, errorState, loading, notice, pageHeader, segmented, sourceLine, statusBadge, toast } from "../core/ui.js";
import { picker } from "../charts/picker.js";
import { loadState, narrow, saveState } from "../charts/state.js";

export const title = "Compare";
export const nav = "Compare";
export const group = "Research";
export const icon = "compare";
export const styles = true;

const MAX = 6;
let leave = () => {};

const MARKUP = `
<div id="head"></div>
<div id="controls" class="toolbar"></div>
<div id="chips" class="chips"></div>
<div id="messages"></div>
<div id="result"></div>`;

export async function mount(root, params, ctx) {
  const $ = build(root, MARKUP);
  $("head").append(pageHeader("Compare"));
  const state = await loadState(ctx, "compare", { symbols: [], range: "6M", tf: "1d" });
  if (ctx.signal.aborted) return;
  if (params.query.symbols) state.symbols = [...new Set(params.query.symbols.toUpperCase().split(",").filter(Boolean))].slice(0, MAX);
  let chart = null, data = null, run = 0;
  const save = () => saveState(ctx, "compare", state);
  const color = (symbol) => `--cmp-${state.symbols.indexOf(symbol) + 1}`;

  function add(symbol) {
    symbol = symbol.toUpperCase();
    if (state.symbols.includes(symbol)) return toast(`${symbol} is already shown.`);
    if (state.symbols.length >= MAX) return toast(`Six tickers is the limit. Remove one first.`);
    state.symbols.push(symbol);
    form.input.value = "";
    changed();
  }
  const form = picker(ctx, { label: "Ticker to add", placeholder: "Add a ticker", submit: "Add", onPick: add });
  form.id = "compare-add";
  $("controls").append(form,
    segmented([{ value: "1d", label: "Daily" }, { value: "1w", label: "Weekly" }], state.tf, (v) => { state.tf = v; changed(); }, { label: "Timeframe" }),
    segmented(["3M", "6M", "1Y", "2Y", "All"], state.range, (v) => { state.range = v; changed(); }, { label: "Date range" }));

  function changed() {
    save();
    history.replaceState(null, "", ctx.href("compare", null, state.symbols.length ? { symbols: state.symbols.join(",") } : null));
    load();
  }

  function drawChips() {
    $("chips").replaceChildren(...state.symbols.map((s) => {
      const c = chip(s, { onRemove: () => { state.symbols = state.symbols.filter((x) => x !== s); changed(); } });
      const swatch = el("i", "", { className: "swatch" });
      swatch.style.background = css(color(s));
      c.prepend(swatch);
      return c;
    }));
  }

  function draw() {
    chart?.remove(); chart = null;
    const holder = root.querySelector(".compare-holder");
    if (!holder || !data?.series.length) return;
    const LC = window.LightweightCharts;
    const theme = chartTheme();
    // Pinned to the first date, so its label is moved inside the edge and not cut.
    chart = LC.createChart(holder, { ...theme, timeScale: { ...theme.timeScale, fixLeftEdge: true }, localization: { priceFormatter: (v) => `${num(v, 1)}%` } });
    data.series.forEach((s, i) => {
      const line = chart.addSeries(LC.LineSeries, { color: css(color(s.symbol)), lineWidth: 2, title: narrow() ? "" : s.symbol, priceLineVisible: false });
      line.setData(s.points.map((p) => ({ time: p.time, value: p.pct })));
      if (!i) line.createPriceLine({ price: 0, color: css("--muted"), lineWidth: 1, lineStyle: LC.LineStyle.Dashed, axisLabelVisible: false });
    });
    chart.timeScale().fitContent();
  }

  function show() {
    const week = state.tf === "1w";
    const failed = data.failed.map((f) => notice(`${f.symbol} left out. ${f.reason}`));
    failed.push(...data.series.filter((s) => s.warning).map((s) => notice(`${s.symbol}: ${s.warning}`)));
    if (data.reason) failed.push(notice(data.reason));
    $("messages").replaceChildren(...failed);
    if (!data.series.length) return $("result").replaceChildren(emptyState("Nothing to draw. Add a ticker with price history."));
    const holder = el("div", "", { className: "chart-box compare-holder" });
    holder.setAttribute("role", "img");
    holder.setAttribute("aria-label", "Percent change of each ticker. The table below has the returns.");
    const currencies = [...new Set(data.series.map((s) => s.currency).filter(Boolean))];
    const note = el("p", `Percent change in closing price since ${week ? "the week of " : ""}${data.base_date}, the first ${week ? "week" : "date"} they all have. Dividends are not included.`
      + (currencies.length > 1 ? ` Each line is in its own listing currency (${currencies.join(", ")}); exchange rate moves are not included.` : ""), { className: "muted small" });
    const table = dataTable({
      label: "Returns", rows: data.series, key: (s) => s.symbol, href: (s) => ctx.href("chart", s.symbol),
      columns: [
        { key: "symbol", label: "Ticker", cell: (s) => { const i = el("i", "", { className: "swatch" }); i.style.background = css(color(s.symbol)); const name = el("b"); name.append(i, s.symbol); return [name, el("small", s.name ?? "")]; }, value: (s) => s.symbol },
        { key: "return_pct", label: "Change", numeric: true, priority: 1, value: (s) => s.return_pct, cell: (s) => change(s.return_pct) },
        { key: "base_close", label: "Start", numeric: true, value: (s) => s.base_close, cell: (s) => price(s.base_close, s.currency) },
        { key: "last_close", label: "Latest", numeric: true, value: (s) => s.last_close, cell: (s) => price(s.last_close, s.currency) },
        { key: "status", label: "Data", wide: true, sortable: false, cell: (s) => { const box = el("span", `last bar ${s.last_bar} `); box.append(statusBadge(s.status)); return box; } }],
    });
    const oldest = data.series.map((s) => s.fetched_at).sort()[0];
    $("result").replaceChildren(holder, note, table, sourceLine({ source: "Yahoo Finance (unofficial)", detail: "oldest of these", fetched_at: oldest }));
    draw();
  }

  async function load() {
    const id = ++run;
    drawChips();
    if (!state.symbols.length) {
      data = null; chart?.remove(); chart = null;
      $("messages").replaceChildren();
      return $("result").replaceChildren(emptyState("Add up to six tickers to compare how they have moved."));
    }
    $("result").replaceChildren(loading("Loading comparison", 4));
    try {
      const got = await ctx.api(`/compare?symbols=${encodeURIComponent(state.symbols.join(","))}&range=${state.range}&tf=${state.tf}`, { timeout: 60000 });
      if (id !== run || ctx.signal.aborted) return;
      data = got;
      // The server may rewrite a ticker (BRK.B to BRK-B); keep the chips and colours matching.
      if (!got.failed.length) { state.symbols = got.series.map((s) => s.symbol); drawChips(); }
      show();
    } catch (e) {
      if (id === run && !ctx.signal.aborted && e.message) { $("messages").replaceChildren(); $("result").replaceChildren(errorState(e.message, { onRetry: load })); }
    }
  }

  const offTheme = ctx.bus.on("theme:changed", () => { if (data) { drawChips(); show(); } });
  leave = () => { run++; offTheme(); chart?.remove(); chart = null; };
  await load();
}

export function unmount() { leave(); leave = () => {}; }

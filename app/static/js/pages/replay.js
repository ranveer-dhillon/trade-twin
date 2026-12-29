// Practice on past data, one bar at a time. The server sends nothing after the current bar,
// so this page only draws what it receives.
import { send } from "../core/api.js";
import { build, css, el } from "../core/dom.js";
import { num, price, priceDigits, SETUP, when } from "../core/format.js";
import { button, change, chartTheme, check, dataTable, errorState, field, inlineConfirm, input, loading, notice, pageHeader, section, segmented, select, statStrip, toast } from "../core/ui.js";

export const title = "Replay";
export const nav = "Replay";
export const group = "Research";
export const icon = "replay";
export const styles = true;

const SPEEDS = { "1x": 1200, "2x": 600, "4x": 300 };
const REASON = { stop: "Stop", stop_gap: "Gap through stop", target: "Target", target_gap: "Gap over target",
  manual: "Sold at open", session_end: "Replay ended", end_of_data: "Data ended" };
const AVERAGES = [["sma20", "--ma-1", "20 average"], ["sma50", "--ma-2", "50 average"], ["sma200", "--ma-3", "200 average"]];
const narrow = matchMedia("(max-width: 760px)");
let leave = () => {};

function about(ctx) {
  const p = el("p", "Uses downloaded daily prices; get them with Download all lists on the ", { className: "muted small" });
  p.append(el("a", "Data page", { href: ctx.href("data") }), ". Orders fill at the next open, with the same rules as the backtest. Prices are adjusted for any later share splits.");
  return p;
}

const MARKUP = `
<div id="top"></div>
<div id="setup"></div>
<div id="play" hidden>
  <div id="status" role="status"></div>
  <div id="legend" class="rp-legend"></div>
  <div id="chart" class="chart-box rp-chart" role="img"></div>
  <div id="controls" class="toolbar"></div>
  <div class="cols">
    <div id="ticket" class="panel"></div>
    <div id="rules" class="panel" hidden></div>
  </div>
  <div id="trades"></div>
</div>
<div id="history"></div>`;

export async function mount(root, { arg, query }, ctx) {
  const $ = build(root, MARKUP);
  $("top").append(pageHeader("Replay", { sub: "Practice only. Nothing here is a real trade or goes in your journal." }));
  let view = null, chart = null, candles, lines, markers, priceLines = [], timer = null, speed = "1x", playing = false, busy = false, showRules = false;

  const stop = () => { playing = false; clearTimeout(timer); };
  const dropChart = () => { chart?.remove(); chart = null; };

  /* ---- server ---- */
  async function call(path, options) {
    if (busy) return false;
    busy = true;
    try {
      const got = await ctx.api("/replay/session" + path, options);
      if (ctx.signal.aborted) return false;
      draw(got);
      return true;
    } catch (e) {
      stop(); paintControls();
      if (e.message && !ctx.signal.aborted) toast(e.message, { tone: "error" });
      return false;
    } finally { busy = false; }
  }
  const step = (bars = 1) => view?.has_next ? call("/step", send("POST", { bars })) : false;

  async function tick() {
    if (!playing) return;
    const ok = await step(1);
    // stop when an order fills or closes, so it can be looked at
    if (!ok || !view.has_next || view.event) { stop(); paintControls(); return; }
    timer = setTimeout(tick, SPEEDS[speed]);
  }
  function toggle() {
    if (playing) stop();
    else if (view?.has_next) { playing = true; timer = setTimeout(tick, SPEEDS[speed]); }
    paintControls();
  }

  /* ---- start form ---- */
  function setupForm(resume) {
    stop(); dropChart();
    $("play").hidden = true;
    const symbol = input({ value: arg ?? "", placeholder: "AAPL, SHOP.TO", autocomplete: "off", spellcheck: false });
    const random = check("Random ticker", { checked: false });
    const market = select([{ value: "US", label: "US" }, { value: "TSX", label: "TSX" }], "US");
    const marketField = field("Market", market);
    const from = input({ type: "date", value: query.from ?? "" });
    const hidden = check("Hide the ticker and dates until the end", { checked: false });
    const num_ = (value, min, max) => input({ type: "number", value, step: "any", min, max, required: true, inputMode: "decimal" });
    const capital = num_(100000, 1000), risk = num_(1, 0.01, 10), fee = num_(5, 0, 1000), slip = num_(0.1, 0, 5);
    const symbolField = field("Ticker", symbol);
    const sync = () => { const on = random.querySelector("input").checked; symbolField.hidden = on; marketField.hidden = !on; symbol.required = !on; };
    random.querySelector("input").onchange = sync;
    const problem = el("p", "", { className: "error" });
    problem.setAttribute("role", "status");
    const form = el("form", "", { className: "panel" });
    const grid = el("div", "", { className: "rp-grid" });
    grid.append(symbolField, marketField, field("Start date", from, { hint: "Blank: a random date." }),
      field("Practice capital", capital), field("Risk per trade, %", risk), field("Fee per fill", fee), field("Slippage, %", slip));
    const flags = el("div", "", { className: "rp-flags" });
    flags.append(random, hidden);
    const actions = el("div", "", { className: "toolbar" });
    actions.append(button("Start replay", { variant: "primary", type: "submit" }));
    if (resume) actions.append(button("Back to the current replay", { onClick: () => { $("setup").replaceChildren(); draw(resume); } }));
    form.append(grid, flags, about(ctx), problem, actions);
    sync();
    form.onsubmit = async (e) => {
      e.preventDefault();
      problem.textContent = "";
      const isRandom = random.querySelector("input").checked;
      try {
        const got = await ctx.api("/replay/session", send("POST", {
          symbol: isRandom ? null : symbol.value.trim(), market: market.value, from: from.value || null, hidden: hidden.querySelector("input").checked,
          capital: Number(capital.value), risk_pct: Number(risk.value), fee: Number(fee.value), slippage_pct: Number(slip.value) }));
        if (ctx.signal.aborted) return;
        history.replaceState(null, "", ctx.href("replay"));  // the address must not name a hidden ticker
        $("setup").replaceChildren();
        draw(got); results();
      } catch (err) {
        if (ctx.signal.aborted) return;
        problem.textContent = err.message;
        if (err.message.includes("Data page")) problem.append(" ", el("a", "Open the Data page", { href: ctx.href("data") }));
      }
    };
    $("setup").replaceChildren(section("New replay", {}, form));
  }

  /* ---- chart ---- */
  function makeChart() {
    dropChart();
    const LC = window.LightweightCharts, theme = chartTheme();
    chart = LC.createChart($("chart"), theme);
    if (view.hidden) chart.applyOptions({ timeScale: { visible: false }, crosshair: { vertLine: { labelVisible: false } } });
    const up = css("--candle-up"), down = css("--candle-down");
    const d = priceDigits(view.close);
    candles = chart.addSeries(LC.CandlestickSeries, { upColor: "rgba(0,0,0,0)", borderUpColor: up, wickUpColor: up,
      downColor: down, borderDownColor: down, wickDownColor: down, priceFormat: { type: "price", precision: d, minMove: 10 ** -d } });
    lines = AVERAGES.map(([key, color]) => [key, chart.addSeries(LC.LineSeries, { color: css(color), lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false })]);
    markers = LC.createSeriesMarkers(candles, []);
    priceLines = [];
    chart.subscribeCrosshairMove((p) => legend(view.bars.find((b) => b.time === p.time)));
  }

  function legend(bar) {
    bar ??= view.bars.at(-1);
    const d = priceDigits(view.close);
    const item = (text, color) => {
      const s = el("span");
      if (color) { const i = el("i"); i.style.background = css(color); s.append(i); }
      s.append(text);
      return s;
    };
    $("legend").replaceChildren(item(view.hidden ? `Day ${bar.day}` : `${bar.time} (day ${bar.day})`),
      item(`O ${num(bar.open, d)}`), item(`H ${num(bar.high, d)}`), item(`L ${num(bar.low, d)}`), item(`C ${num(bar.close, d)}`),
      ...AVERAGES.map(([k, c, l]) => item(`${l} ${num(bar[k], d)}`, c)));
  }

  function paintChart() {
    const range = chart.timeScale().getVisibleLogicalRange();
    candles.setData(view.bars);
    lines.forEach(([key, s]) => s.setData(view.bars.map((b) => b[key] == null ? { time: b.time } : { time: b.time, value: b[key] })));
    const first = view.bars[0].day;
    const mark = (date, entry, at) => {
      const bar = view.bars.find((b) => b.time === date);
      return bar && bar.day >= first ? { time: date, position: entry ? "belowBar" : "aboveBar", shape: entry ? "arrowUp" : "arrowDown",
        color: css("--text"), text: `${entry ? "Buy" : "Sell"} ${price(at)}` } : null;
    };
    const marks = view.trades.flatMap((t) => [mark(t.entry_date, true, t.entry), mark(t.exit_date, false, t.exit)]);
    if (view.position) marks.push(mark(view.position.entry_date, true, view.position.entry));
    markers.setMarkers(marks.filter(Boolean).sort((a, b) => a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
    priceLines.forEach((l) => candles.removePriceLine(l));
    const held = view.position ?? view.order;
    priceLines = !held ? [] : [["Entry", view.position?.entry, 0], ["Stop", held.stop, 2], ["Target", held.target, 2]]
      .filter(([, v]) => v != null)
      .map(([title_, v, style]) => candles.createPriceLine({ price: v, color: css("--text"), lineWidth: 1, lineStyle: style, title: title_, axisLabelVisible: true }));
    const span = range ? range.to - range.from : (narrow.matches ? 60 : 130);
    const end = view.bars.length + (narrow.matches ? 10 : 6);  // room for the last marker's label
    chart.timeScale().setVisibleLogicalRange({ from: end - span, to: end });
    legend();
  }

  /* ---- controls ---- */
  function paintControls() {
    if (!view) return;
    const next = button("Next bar", { variant: "primary", onClick: () => { stop(); step(1); paintControls(); }, disabled: !view.has_next });
    const play = button(playing ? "Pause" : "Play", { onClick: toggle, disabled: !view.has_next, pressed: playing });
    const nodes = [next, play, button("5 bars", { onClick: () => { stop(); step(5); paintControls(); }, disabled: !view.has_next }),
      segmented(Object.keys(SPEEDS), speed, (v) => { speed = v; }, { label: "Play speed" }),
      button("Setup rules", { pressed: showRules, onClick: () => { showRules = !showRules; paintRules(); paintControls(); } }),
      view.finished ? null : inlineConfirm("End and reveal", () => { stop(); return call("/finish", send("POST", {})); },
        { question: "End this replay?", icon: "check" }),
      button("New replay", { onClick: () => setupForm(view) })];
    const focused = [...$("controls").querySelectorAll("button")].indexOf(document.activeElement);
    $("controls").replaceChildren(...nodes.filter(Boolean));
    if (focused >= 0) $("controls").querySelectorAll("button")[focused]?.focus({ preventScroll: true });
  }

  function paintRules() {
    $("rules").hidden = !showRules;
    if (!showRules) return;
    const d = priceDigits(view.close);
    const value = (r, v) => v == null ? "N/A" : r.unit === "x" ? `${num(v)}x` : r.unit === "n" ? num(v, 1) : num(v, d);
    $("rules").replaceChildren(el("h2", "Setup rules at this bar"), ...Object.entries(view.signals).flatMap(([setup, s]) => {
      const head = el("h3", `${SETUP[setup]}: ${s.matched == null ? "not enough history" : s.matched ? "matches" : "does not match"}`);
      const ul = el("ul", "", { className: "rp-rules" });
      ul.append(...s.rules.map((r) => {
        const li = el("li");
        li.append(el("b", r.ok == null ? "N/A" : r.ok ? "Yes" : "No"), el("span", `${r.label}: ${value(r, r.value)} ${r.op} ${value(r, r.threshold)}`));
        return li;
      }));
      return [head, ul];
    }));
  }

  function paintTicket() {
    const box = $("ticket");
    const head = el("h2", "Practice order");
    if (view.finished) return box.replaceChildren(head, el("p", "This replay has ended. Start a new one to practise again."));
    const p = view.position;
    if (p) {
      const actions = el("div", "", { className: "toolbar" });
      actions.append(view.exit_order ? button("Cancel the sell order", { onClick: () => call("/order", { method: "DELETE" }) })
        : button("Sell at next open", { onClick: () => call("/exit", send("POST", {})) }));
      return box.replaceChildren(head, statStrip([
        { label: "Shares", value: num(p.shares, 0), sub: `held ${p.held} ${p.held === 1 ? "day" : "days"}` },
        { label: "Entry", value: price(p.entry) }, { label: "Stop", value: price(p.stop) },
        { label: "Target", value: p.target == null ? "None" : price(p.target) },
        { label: "Open result", value: change(p.pnl, { suffix: ` ${view.currency}` }), sub: `${num(p.r)} R` }]), actions);
    }
    if (view.order) {
      return box.replaceChildren(head, el("p", `Buy at the next open. Stop ${price(view.order.stop)}, target ${view.order.target == null ? "none" : price(view.order.target)}. The size is set at the fill from your ${view.risk_pct}% risk.`),
        button("Cancel order", { onClick: () => call("/order", { method: "DELETE" }) }));
    }
    const stopAt = input({ type: "number", step: "any", min: 0, value: view.suggested?.stop ?? "", required: true, inputMode: "decimal" });
    const target = input({ type: "number", step: "any", min: 0, value: view.suggested?.target ?? "", inputMode: "decimal" });
    const form = el("form");
    const grid = el("div", "", { className: "rp-grid" });
    grid.append(field("Stop", stopAt), field("Target (optional)", target));
    form.append(grid, el("p", `Suggested stop is 2 ATR under the close, target 4 ATR over. Risk ${view.risk_pct}% of ${num(view.cash, 0)} ${view.currency}.`, { className: "muted small" }),
      button("Buy at next open", { type: "submit", disabled: !view.has_next }));
    form.onsubmit = (e) => { e.preventDefault(); call("/order", send("POST", { stop: Number(stopAt.value), target: target.value ? Number(target.value) : null })); };
    box.replaceChildren(head, form);
  }

  function paintTrades() {
    const t = view.totals;
    const table = dataTable({
      label: "Practice trades in this replay", rows: view.trades, key: (x) => `${x.entry_date} ${x.exit_date}`,
      empty: "No practice trades yet in this replay.",
      columns: [
        { key: "entry_date", label: "Bought", cell: (x) => view.hidden ? "Hidden date" : x.entry_date, value: (x) => x.entry_date },
        { key: "pnl", label: "Result", numeric: true, priority: 1, cell: (x) => change(x.pnl, { suffix: "" }), value: (x) => x.pnl },
        { key: "r", label: "R", numeric: true, priority: 1, cell: (x) => num(x.r), value: (x) => x.r },
        { key: "entry", label: "Entry", numeric: true, cell: (x) => price(x.entry), value: (x) => x.entry },
        { key: "exit", label: "Exit", numeric: true, cell: (x) => price(x.exit), value: (x) => x.exit },
        { key: "exit_reason", label: "Why", cell: (x) => REASON[x.exit_reason], value: (x) => x.exit_reason },
      ],
    });
    $("trades").replaceChildren(section("Practice trades", { sub: `${t.trades} closed, ${num(t.total_r)} R, ${num(t.pnl)} ${view.currency}` }, table));
  }

  function draw(next) {
    const first = !view || view.hidden !== next.hidden || !chart || $("play").hidden;
    view = next;
    $("play").hidden = false;
    if (first) makeChart();
    const who = view.hidden ? "Hidden ticker" : `${view.symbol}${view.name ? ` · ${view.name}` : ""}`;
    const head = el("div", "", { className: "rp-head" });
    head.append(el("h2", who), el("span", view.hidden ? `Day ${view.day}` : `${view.date} · day ${view.day}`, { className: "muted" }),
      el("span", `Close ${price(view.close, view.currency)}`));
    const messages = [view.event, !view.has_next && !view.finished ? "This is the last bar of the data." : null].filter(Boolean);
    $("status").replaceChildren(head, ...messages.map((m) => notice(m, { tone: "info" })));
    $("chart").setAttribute("aria-label", `Daily candles up to the current bar, close ${price(view.close)}`);
    paintChart(); paintControls(); paintTicket(); paintRules(); paintTrades();
    if (view.finished) { stop(); results(); }
  }

  async function results() {
    let rows;
    try { rows = await ctx.api("/replay/results"); }
    catch (e) { if (!ctx.signal.aborted) $("history").replaceChildren(errorState(e.message, { onRetry: results })); return; }
    const table = dataTable({
      label: "Past practice replays", rows, key: (r) => r.at + r.symbol, empty: "Finished replays with practice trades are listed here.",
      columns: [
        { key: "symbol", label: "Ticker", value: (r) => r.symbol },
        { key: "total_r", label: "Total R", numeric: true, priority: 1, cell: (r) => num(r.total_r), value: (r) => r.total_r },
        { key: "pnl", label: "Result", numeric: true, priority: 1, cell: (r) => change(r.pnl, { suffix: ` ${r.currency}` }), value: (r) => r.pnl },
        { key: "trades", label: "Trades", numeric: true, cell: (r) => `${r.trades}, ${r.wins} won`, value: (r) => r.trades },
        { key: "from", label: "Period", cell: (r) => `${r.from} to ${r.to}`, value: (r) => r.from },
        { key: "at", label: "Practised", priority: 3, cell: (r) => when(r.at), value: (r) => r.at },
      ],
    });
    const clear = rows.length ? inlineConfirm("Clear results", async () => {
      try { await ctx.api("/replay/results", { method: "DELETE" }); results(); }
      catch (e) { toast(e.message, { tone: "error" }); }
    }, { question: "Clear all practice results?" }) : null;
    $("history").replaceChildren(section("Practice results", { sub: "Practice, not real trades", actions: clear ?? undefined }, table));
  }

  /* ---- keys, theme, cleanup ---- */
  const keys = (e) => {
    if (!view || $("play").hidden || e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented
      || e.target.closest("input, select, textarea, dialog, [role=tablist]")) return;
    if (e.key === "ArrowRight") { e.preventDefault(); stop(); step(1); paintControls(); }
    else if (e.key === " " && !e.target.closest("button, a")) { e.preventDefault(); toggle(); }
  };
  addEventListener("keydown", keys);
  const offTheme = ctx.bus.on("theme:changed", () => { if (view && !$("play").hidden) { makeChart(); paintChart(); } });
  leave = () => { stop(); removeEventListener("keydown", keys); offTheme(); dropChart(); };

  async function load() {
    $("setup").replaceChildren(loading("Loading replay"));
    try {
      const got = await ctx.api("/replay/session");
      if (ctx.signal.aborted) return;
      $("setup").replaceChildren();
      // a link to a ticker asks for a new replay; an unfinished one stays one button away
      if (arg || !got.active) setupForm(got.active ? got : null); else draw(got);
      await results();
    } catch (e) {
      if (ctx.signal.aborted) return;
      $("setup").replaceChildren(errorState(e.message, { onRetry: load }),
        button("Start a new replay", { onClick: () => setupForm(null) }));
    }
  }
  await load();
}

export function unmount() { leave(); leave = () => {}; }

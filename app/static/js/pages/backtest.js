// Run the setups over downloaded history. Every figure comes from the server.
import { send } from "../core/api.js";
import { el, tickerLink } from "../core/dom.js";
import { compact, num, price, SETUP, when } from "../core/format.js";
import { button, change, check, dataTable, emptyState, errorState, field, input, lineChart, loading, notice, pageHeader, progressBar, section, select, statStrip, toast } from "../core/ui.js";

export const title = "Backtest";
export const nav = "Backtest";
export const group = "Research";
export const icon = "backtest";
export const styles = true;

const REASON = { stop: "Stop", stop_gap: "Gap through stop", target: "Target", target_gap: "Gap over target",
  max_hold: "Time limit", trend: "Below 50 average", end_of_data: "Still open at the end" };
const narrow = matchMedia("(max-width: 760px)");
let leave = () => {};

const pct = (v, d = 1) => v == null ? "N/A" : `${num(v, d)}%`;
const setupNames = (list) => list.map((s) => SETUP[s]).join(" and ");
// A problem that needs prices gets the link to where they are downloaded.
const complain = (node, message, ctx) => {
  node.textContent = message;
  if (message.includes("Data page")) node.append(" ", el("a", "Open the Data page", { href: ctx.href("data") }));
};

const MEASURES = [
  ["Return, this order", (s) => change(s.return_pct)], ["Return a year", (s) => change(s.cagr_pct)],
  ["Max drawdown", (s) => pct(s.max_drawdown_pct)], ["Longest drawdown, days", (s) => num(s.max_drawdown_sessions, 0)],
  ["Trades", (s) => num(s.trades, 0)], ["Win rate", (s) => pct(s.win_rate)],
  ["Average R", (s) => num(s.avg_r)], ["Median R", (s) => num(s.median_r)],
  ["Average profit a trade", (s, c) => s.expectancy == null ? "N/A" : `${num(s.expectancy)} ${c}`],
  ["Profit factor", (s) => num(s.profit_factor)], ["Average days held", (s) => num(s.avg_hold, 1)],
  ["Money invested", (s) => pct(s.exposure_pct, 0)],
];

function sideBySide(label, columns, rows, heading = "Measure") {
  return dataTable({
    label, rows, key: (r) => r.name,
    columns: [{ key: "name", label: heading, sortable: false },
      ...columns.map((c) => ({ key: c.key, label: c.label, numeric: true, sortable: false, cell: (r) => r.cells[c.key] }))],
  });
}

function periodTables(run) {
  const s = run.stats;
  const periods = [["in_sample", "In sample"], ["out_of_sample", "Out of sample"], ["all", "Whole run"]]
    .filter(([k]) => s[k]).map(([key, label]) => ({ key, label }));
  const cells = (f) => Object.fromEntries(periods.map((p) => [p.key, f(s[p.key])]));
  const own = sideBySide("Results by period, this order", periods, MEASURES.map(([name, f]) => ({ name, cells: cells((x) => f(x, run.currency)) })),
    "This order only");
  const typical = (x, key) => change(run.luck.runs ? run.luck[key]?.median : x.return_pct);
  const holds = [["Return, typical random order", typical], ["Return, this order", (x) => change(x.return_pct)], ["Return, buy and hold", (x) => change(x.buy_hold?.return_pct)],
    [`Return, ${run.benchmark.name}`, (x) => change(x.benchmark?.return_pct)],
    ["Max drawdown, this order", (x) => pct(x.max_drawdown_pct)], ["Max drawdown, buy and hold", (x) => pct(x.buy_hold?.max_drawdown_pct)],
    [`Max drawdown, ${run.benchmark.name}`, (x) => pct(x.benchmark?.max_drawdown_pct)]];
  const versus = sideBySide("Against buy and hold", periods,
    holds.map(([name, f]) => ({ name, cells: Object.fromEntries(periods.map((p) => [p.key, f(s[p.key], p.key)])) })));
  return [own, versus];
}

export async function mount(root, { query }, ctx) {
  // On a phone the rules fold away so that an open result is on the first screen.
  const rulesBox = el("details", "", { className: "panel bt-rules", open: true }), formBox = el("div"), jobBox = el("div"), resultBox = el("div"), savedBox = el("div");
  rulesBox.append(el("summary", "Rules and new run"), formBox);
  root.append(pageHeader("Backtest", { sub: "Daily bars, long only. Past results, not a forecast." }), rulesBox, jobBox, resultBox, savedBox);
  let timer = null, charts = [], open = null;
  narrow.addEventListener("change", () => { if (!narrow.matches) rulesBox.open = true; }, { signal: ctx.signal });
  const clearCharts = () => { charts.forEach((c) => c.remove()); charts = []; };
  leave = () => { clearTimeout(timer); clearCharts(); };

  let options;
  formBox.append(loading("Loading settings"));
  try { options = await ctx.api("/backtests/options"); }
  catch (e) { if (!ctx.signal.aborted) formBox.replaceChildren(errorState(e.message, { onRetry: () => location.reload() })); return; }
  const d = options.defaults;

  /* ---- form ---- */
  const number = (name, value, min, max) => input({ type: "number", name, value, step: "any", min, max, required: true, inputMode: "decimal" });
  const list = select([...options.lists.map((l) => ({ value: l.value, label: `${l.label} (${l.downloaded} of ${l.symbols} downloaded)` })),
    { value: "typed", label: "Tickers I type" }], "tsx");
  const tickers = input({ placeholder: "AAPL, MSFT", autocomplete: "off", spellcheck: false });
  const market = select([{ value: "", label: "Not needed" }, { value: "US", label: "US only (USD)" }, { value: "TSX", label: "TSX only (CAD)" }], "");
  const tickerField = field("Tickers", tickers, { hint: "Separate with commas or spaces." });
  const marketField = field("Market", market, { hint: "A run uses one currency." });
  const setups = ["pullback", "breakout"].map((s) => check(SETUP[s], { value: s, checked: query.setup ? query.setup === s : d.setups.includes(s) }));
  const trend = check("Also sell after a close below the 50-day average", { checked: false });
  const from = input({ type: "date" }), to = input({ type: "date" });
  const nums = {
    stop_atr: field("Stop, in ATR below entry", number("stop_atr", d.stop_atr, 0.25, 10)),
    target_r: field("Target, in R", number("target_r", d.target_r, 0.25, 20)),
    max_hold: field("Longest hold, days", number("max_hold", d.max_hold, 1, 250)),
    max_positions: field("Positions at once", number("max_positions", d.max_positions, 1, 100)),
    capital: field("Starting capital", number("capital", d.capital, 1000)),
    risk_pct: field("Risk per trade, %", number("risk_pct", d.risk_pct, 0.01, 10)),
    fee: field("Fee per fill", number("fee", d.fee, 0, 1000)),
    slippage_pct: field("Slippage, %", number("slippage_pct", d.slippage_pct, 0, 5)),
    oos_pct: field("Out of sample, last %", number("oos_pct", d.oos_pct, 0, 90)),
  };
  if (query.symbol) { list.value = "typed"; tickers.value = query.symbol.toUpperCase(); }
  const sync = () => {
    tickerField.hidden = list.value !== "typed";
    marketField.hidden = !(list.value === "typed" || list.value.startsWith("watchlist:"));
  };
  list.onchange = sync; sync();
  const run = button("Run backtest", { variant: "primary", type: "submit" });
  const problem = el("p", "", { className: "error" });
  problem.setAttribute("role", "status");
  const form = el("form", "", { className: "bt-form" });
  const grid = el("div", "", { className: "bt-grid" });
  grid.append(field("Tickers to test", list), tickerField, marketField, field("From", from, { hint: "Blank: as early as the data allows." }),
    field("To", to, { hint: "Blank: latest." }), ...Object.values(nums));
  const flags = el("div", "", { className: "bt-flags" });
  flags.append(el("span", "Setups", { className: "muted" }), ...setups, trend);
  form.append(grid, flags, el("p", "A signal at one day's close buys at the next open. Stop and target are set from that price. Every setting is fixed before the run.", { className: "muted small" }), problem, run);
  formBox.replaceChildren(form);

  form.onsubmit = async (e) => {
    e.preventDefault();
    problem.textContent = "";
    const chosen = setups.map((s) => s.querySelector("input")).filter((c) => c.checked).map((c) => c.value);
    if (!chosen.length) { problem.textContent = "Choose at least one setup."; return; }
    const body = { setups: chosen, trend_exit: trend.querySelector("input").checked, from: from.value || null, to: to.value || null,
      ...Object.fromEntries(Object.entries(nums).map(([k, f]) => [k, Number(f.querySelector("input").value)])) };
    if (list.value === "typed") body.symbols = tickers.value.split(/[\s,]+/).filter(Boolean);
    else body.list = list.value;
    if (!marketField.hidden && market.value) body.market = market.value;
    run.disabled = true;
    try {
      const got = await ctx.api("/backtests", send("POST", body));
      if (got.id) await show(got); else watch(got);
    } catch (err) {
      if (!ctx.signal.aborted) { complain(problem, err.message, ctx); run.disabled = false; }
    }
  };

  /* ---- progress ---- */
  function watch(job) {
    run.disabled = true;
    const bar = progressBar("Backtest progress");
    const cancel = button("Cancel run", { onClick: () => ctx.api("/backtests/job", { method: "DELETE" }).catch((e) => toast(e.message, { tone: "error" })) });
    jobBox.replaceChildren(bar, cancel);
    jobBox.className = "bt-job";
    const update = (j) => bar.set(j.done, j.total, `${j.stage}: ${j.done} of ${j.total}`);
    update(job);
    const poll = async () => {
      try {
        const j = await ctx.api("/backtests/job");
        if (ctx.signal.aborted) return;
        if (j.running) { update(j); timer = setTimeout(poll, 600); return; }
        jobBox.replaceChildren(); run.disabled = false;
        if (j.error) complain(problem, j.error, ctx);
        else if (j.run_id) await show(await ctx.api("/backtests/" + j.run_id));
      } catch (e) {
        if (ctx.signal.aborted) return;
        jobBox.replaceChildren(errorState(e.message, { onRetry: () => watch(job) })); run.disabled = false;
      }
    };
    timer = setTimeout(poll, 600);
  }

  /* ---- result ---- */
  async function show(r) {
    if (ctx.signal.aborted) return;
    run.disabled = false;
    jobBox.replaceChildren();
    open = r;
    history.replaceState(null, "", ctx.href("backtest", null, { run: r.id }));
    clearCharts();
    const s = r.stats.all, p = r.params, luck = r.luck;
    const curve = (key) => r.equity.filter((x) => x[key] != null).map((x) => ({ time: x.date, value: x[key] }));
    const equity = lineChart([
      { name: "Strategy, this order", data: curve("value"), color: "--equity" },
      { name: "Buy and hold, same tickers", data: curve("buy_hold"), color: "--benchmark" },
      { name: r.benchmark.name, data: curve("benchmark"), color: "--cmp-3" },
    ].filter((x) => x.data.length), { height: 300, format: compact, label: "Account value over time against buy and hold" });
    const fall = lineChart([{ name: "Drawdown", data: r.drawdown.map((x) => ({ time: x.date, value: x.pct })), color: "--cmp-2", type: "area" }],
      { height: 160, format: (v) => `${num(v, 0)}%`, label: "Strategy drawdown in percent" });
    charts = [equity, fall];
    const trades = dataTable({
      label: "Trades", rows: r.trades, key: (t) => `${t.symbol} ${t.entry_date} ${t.exit_date}`, href: (t) => ctx.href("chart", t.symbol),
      pageSize: 50, empty: "No trades: no signal fitted the rules in this period.",
      columns: [
        { key: "symbol", label: "Ticker", cell: (t) => [el("b", t.symbol), el("small", SETUP[t.setup] ?? t.setup)], value: (t) => t.symbol },
        { key: "pnl", label: `Profit (${r.currency})`, numeric: true, priority: 1, cell: (t) => change(t.pnl, { suffix: "" }), value: (t) => t.pnl },
        { key: "r", label: "R", numeric: true, priority: 1, cell: (t) => num(t.r), value: (t) => t.r },
        { key: "entry_date", label: "Bought", value: (t) => t.entry_date },
        { key: "entry", label: "At", numeric: true, cell: (t) => price(t.entry), value: (t) => t.entry },
        { key: "exit_date", label: "Sold", value: (t) => t.exit_date },
        { key: "exit", label: "For", numeric: true, cell: (t) => price(t.exit), value: (t) => t.exit },
        { key: "shares", label: "Shares", numeric: true, priority: 3, cell: (t) => num(t.shares, 0), value: (t) => t.shares },
        { key: "exit_reason", label: "Why", cell: (t) => REASON[t.exit_reason], value: (t) => REASON[t.exit_reason] },
      ],
    });
    const gaps = [];
    if (r.symbols.missing.length) {
      const a = el("a", "Download all lists on the Data page", { href: ctx.href("data"), className: "more" });
      gaps.push(el("p", `No prices for ${r.symbols.missing.slice(0, 8).join(", ")}${r.symbols.missing.length > 8 ? " and others" : ""}.`, { className: "muted small" }), a);
    }
    if (r.benchmark.reason) gaps.push(notice(r.benchmark.reason, { tone: "info" }));
    const settings = `${r.symbols.tested} of ${r.symbols.asked} tickers, ${r.equity[0].date} to ${r.equity.at(-1).date}. `
      + `Stop ${p.stop_atr} ATR, target ${p.target_r} R, ${p.max_hold} days at most, ${p.max_positions} positions, risk ${p.risk_pct}%, `
      + `fee ${num(p.fee)}, slippage ${p.slippage_pct}%.`;
    const notes = el("details", "", { className: "bt-notes" });
    notes.append(el("summary", "How this run was worked out, and its limits"), ...r.warnings.slice(1).map((w) => notice(w, { tone: "info" })), ...gaps);
    const hold = (v) => {
      const box = el("span", "Buy and hold ");
      box.append(change(v, { digits: 1 }));
      return box;
    };
    // With signals skipped, two different things are on show: the typical random order and the one ranked run.
    const returns = (typical) => [
      { label: "Return", value: change(typical ? luck.all.median : s.return_pct), sub: hold(s.buy_hold?.return_pct) },
      { label: "Out of sample return", value: change(typical ? luck.out_of_sample?.median : r.stats.out_of_sample?.return_pct),
        sub: !r.stats.split_date ? "No split" : hold(r.stats.out_of_sample?.buy_hold?.return_pct) },
    ];
    const ownRun = [
      { label: "Max drawdown", value: pct(s.max_drawdown_pct), sub: `Buy and hold ${pct(s.buy_hold?.max_drawdown_pct)}` },
      { label: "Trades", value: num(s.trades, 0), sub: `Win rate ${pct(s.win_rate)}` },
      { label: "Average R", value: num(s.avg_r), sub: `Median ${num(s.median_r)}` },
      { label: "Runs on these tickers", value: num(r.runs_on_same_tickers, 0), sub: "More runs, more overfitting" },
    ];
    const only = luck.runs ? ", this order" : "";
    resultBox.replaceChildren(
      section(`${r.label}: ${setupNames(p.setups)}`, { sub: `Run ${when(r.created_at)}` },
        el("p", settings, { className: "muted small" }),
        ...(luck.runs ? [el("h3", `Typical of ${luck.runs} random picking orders`), statStrip(returns(true)),
          el("h3", "This order only: signals picked by past return")] : []),
        statStrip([...returns(false), ...ownRun]),
        ...(luck.runs ? [el("p", "Drawdown, trades, charts and tables below are all from this one order.", { className: "muted small" })] : []),
        ...(luck.runs ? [notice([luck.text, luck.out_of_sample_text].filter(Boolean).join(" "))] : [el("p", luck.reason, { className: "muted small" })]),
        ...r.warnings.slice(0, 1).map((w) => notice(w, { tone: "info" })), notes),
      section(`Account value${only}`, { sub: r.currency }, equity),
      section(`Drawdown${only}`, { sub: "Below the highest value so far" }, fall),
      section("By period", { sub: r.stats.split_date ? `Split on ${r.stats.split_date}; a trade counts where it was bought` : "No split" }, ...periodTables(r)),
      section(`Trades${only}`, { actions: button("Download CSV", { href: `/api/backtests/${r.id}/trades.csv`, icon: "download" }) }, trades));
    if (narrow.matches) { rulesBox.open = false; scrollTo(0, 0); }
    await saved();  // lists a new run, and offers to compare others with this one
  }

  async function compare(a, b) {
    try {
      const [x, y] = await Promise.all([ctx.api("/backtests/" + a), ctx.api("/backtests/" + b)]);
      const cols = [{ key: "a", label: `Run ${x.id}` }, { key: "b", label: `Run ${y.id}` }];
      const setting = [["Tickers", (r) => r.label], ["Setups", (r) => setupNames(r.params.setups)], ["From", (r) => r.equity[0].date],
        ["To", (r) => r.equity.at(-1).date], ["Currency", (r) => r.currency], ["Stop, ATR", (r) => r.params.stop_atr], ["Target, R", (r) => r.params.target_r],
        ["Longest hold", (r) => r.params.max_hold], ["Positions", (r) => r.params.max_positions], ["Risk %", (r) => r.params.risk_pct],
        ["Fee", (r) => r.params.fee], ["Slippage %", (r) => r.params.slippage_pct]];
      const rows = [...setting.map(([name, f]) => ({ name, cells: { a: String(f(x)), b: String(f(y)) } })),
        ...MEASURES.map(([name, f]) => ({ name, cells: { a: f(x.stats.all, x.currency), b: f(y.stats.all, y.currency) } })),
        ...[["Buy and hold return", (r) => change(r.stats.all.buy_hold?.return_pct)],
          ["Out of sample, this order", (r) => change(r.stats.out_of_sample?.return_pct)],
          ["Typical random order", (r) => change(r.luck.runs ? r.luck.all.median : r.stats.all.return_pct)],
          ["Random orders, lowest", (r) => r.luck.runs ? change(r.luck.all.min, { digits: 0 }) : "Not needed"],
          ["Random orders, highest", (r) => r.luck.runs ? change(r.luck.all.max, { digits: 0 }) : "Not needed"],
          ["Random orders this run beats", (r) => r.luck.runs ? `${r.luck.all.below} of ${r.luck.runs}` : "Not needed"],
          ["Typical out of sample", (r) => change(r.luck.runs ? r.luck.out_of_sample?.median : r.stats.out_of_sample?.return_pct)]]
          .map(([name, f]) => ({ name, cells: { a: f(x), b: f(y) } }))];
      clearCharts();
      open = null;
      history.replaceState(null, "", ctx.href("backtest", null, { compare: `${x.id},${y.id}` }));
      if (narrow.matches) rulesBox.open = false;
      resultBox.replaceChildren(section(`Run ${x.id} against run ${y.id}`, { sub: "Whole-run figures of each run's own order, except rows marked typical or random" }, sideBySide("Comparison", cols, rows)));
      resultBox.scrollIntoView({ block: "start" });
    } catch (e) { if (!ctx.signal.aborted) toast(e.message, { tone: "error" }); }
  }

  /* ---- saved runs ---- */
  async function saved() {
    let runs;
    try { runs = await ctx.api("/backtests"); }
    catch (e) { if (!ctx.signal.aborted) savedBox.replaceChildren(errorState(e.message, { onRetry: saved })); return; }
    const table = dataTable({
      label: "Saved runs", rows: runs, key: (r) => r.id, href: (r) => ctx.href("backtest", null, { run: r.id }),
      empty: "No runs yet. Run one above and it is saved here.",
      actions: (r) => [
        ...(open && open.id !== r.id ? [{ label: `Compare with run ${open.id}`, onSelect: () => compare(open.id, r.id) }] : []),
        { label: "Delete", confirm: `Delete run ${r.id}?`, onSelect: async () => {
          try {
            await ctx.api("/backtests/" + r.id, { method: "DELETE" });
            if (open?.id === r.id) { open = null; clearCharts(); resultBox.replaceChildren(); history.replaceState(null, "", ctx.href("backtest")); }
            saved();
          } catch (e) { toast(e.message, { tone: "error" }); }
        } }],
      columns: [
        { key: "id", label: "Run", cell: (r) => [el("b", `${r.id}. ${r.label}`), el("small", setupNames(r.params.setups))], value: (r) => r.id, numeric: false },
        { key: "typical", label: "Typical return", numeric: true, priority: 1, cell: (r) => change(r.summary.typical_return_pct), value: (r) => r.summary.typical_return_pct },
        { key: "return", label: "This order", numeric: true, cell: (r) => change(r.summary.return_pct), value: (r) => r.summary.return_pct },
        { key: "oos", label: "Typical out of sample", numeric: true, cell: (r) => change(r.summary.typical_out_of_sample_return_pct), value: (r) => r.summary.typical_out_of_sample_return_pct },
        { key: "hold", label: "Buy and hold", numeric: true, cell: (r) => change(r.summary.buy_hold_return_pct), value: (r) => r.summary.buy_hold_return_pct },
        { key: "trades", label: "Trades, this order", numeric: true, cell: (r) => num(r.summary.trades, 0), value: (r) => r.summary.trades },
        { key: "period", label: "Period", priority: 3, cell: (r) => `${r.from} to ${r.to}`, value: (r) => r.from },
        { key: "created_at", label: "Run at", priority: 3, cell: (r) => when(r.created_at), value: (r) => r.created_at },
      ],
    });
    savedBox.replaceChildren(section("Saved runs", { sub: "Open one, then use a row's menu to compare" }, table));
  }

  async function openRun(id) {
    resultBox.replaceChildren(loading("Loading run", 5));
    try { await show(await ctx.api("/backtests/" + id)); }
    catch (e) { if (!ctx.signal.aborted) resultBox.replaceChildren(errorState(e.message, { onRetry: () => openRun(id) })); }
  }
  // A saved run's link changes only the query, which the router turns into a new mount.
  if (query.run) await openRun(query.run);
  else if (/^\d+,\d+$/.test(query.compare ?? "")) await compare(...query.compare.split(","));
  else resultBox.replaceChildren(emptyState("No run open. Set the rules and run, or open a saved run below."));
  try {
    const job = await ctx.api("/backtests/job");
    if (job.running) watch(job);
  } catch { /* the form still works */ }
  if (!open) await saved();
}

export function unmount() { leave(); leave = () => {}; }

// The journal: one entry per trade, statistics, the weekly review and broker CSV import.
import { send } from "../core/api.js";
import { el, link, loadStyle, say } from "../core/dom.js";
import { num, price, priceDigits, when } from "../core/format.js";
import { setupName } from "../panels/trades.js";
import { button, change, chip, dataTable, emptyState, errorState, field, input, lineChart, loading, notice, pageHeader, section, segmented, select, statStrip } from "../core/ui.js";

export const title = "Journal";
export const nav = "Journal";
export const group = "Trading";
export const icon = "journal";
export const styles = true;

let leave = () => {};
export function unmount() { leave(); leave = () => {}; }

const VIEWS = [["trades", "Trades"], ["stats", "Statistics"], ["weekly", "Weekly review"], ["import", "Import"]];
const cost = (v) => v == null ? "N/A" : num(v, priceDigits(v));
const r = (v) => v == null ? "N/A" : `${v > 0 ? "+" : ""}${num(v, 2)}R`;
const area = (name, value, rows = 3) => { const t = el("textarea", "", { name, rows, maxLength: 4000 }); t.value = value ?? ""; return t; };

export async function mount(root, { arg, query }, ctx) {
  loadStyle("panels/trades");
  const box = el("div");
  let view = VIEWS.some(([v]) => v === query.tab) ? query.tab : "trades", tag = null, chart = null, loadId = 0;
  const drop = () => { chart?.remove(); chart = null; };
  leave = () => { loadId++; drop(); };

  if (arg) {
    root.append(pageHeader("Journal entry", { actions: button("All trades", { href: ctx.href("journal") }) }), box);
    return show(() => detail(Number(arg)));
  }
  const tabs = segmented(VIEWS.map(([value, label]) => ({ value, label })), view, (v) => {
    view = v; history.replaceState(null, "", ctx.href("journal", null, v === "trades" ? {} : { tab: v })); refresh();
  }, { label: "View" });
  root.append(pageHeader("Journal"), tabs, box);
  const refresh = () => show({ trades: tradesView, stats: statsView, weekly: weeklyView, import: importView }[view]);
  return refresh();

  async function show(make) {
    const id = ++loadId;
    drop();
    box.replaceChildren(loading("Loading journal", 4));
    try {
      const nodes = await make();
      if (id === loadId) box.replaceChildren(...nodes);
    } catch (e) { if (id === loadId && !ctx.signal.aborted) box.replaceChildren(errorState(e.message, { onRetry: () => show(make) })); }
  }

  function tradeTable(rows, label, empty) {
    return dataTable({
      label, rows, key: (t) => t.id, href: (t) => ctx.href("journal", String(t.id)), empty,
      columns: [
        { key: "symbol", label: "Ticker", value: (t) => t.symbol, cell: (t) => [el("b", t.symbol), el("small", `${t.opened} to ${t.closed ?? "open"}`)] },
        { key: "pnl", label: "P/L (CAD)", numeric: true, priority: 1, value: (t) => t.realized_pnl_cad, cell: (t) => change(t.realized_pnl_cad, { suffix: "", missing: t.realized_pnl == null ? "Open" : "N/A" }) },
        { key: "r", label: "R", numeric: true, value: (t) => t.r_multiple, cell: (t) => r(t.r_multiple) },
        { key: "setup", label: "Setup", value: (t) => t.setup || null, cell: (t) => setupName(t.setup) || "Not set" },
        { key: "tags", label: "Tags", priority: 3, sortable: false, cell: (t) => t.entry?.tags.join(", ") || "None" },
        { key: "notes", label: "Notes", priority: 3, sortable: false, cell: (t) => t.entry?.thesis || t.entry?.review ? "Written" : "Not yet" },
      ],
    });
  }

  function partialTable(rows) {
    return dataTable({
      label: "Partial exits this week", rows, key: (x) => `${x.id} ${x.date}`, href: (x) => ctx.href("journal", String(x.id)),
      columns: [
        { key: "symbol", label: "Ticker", value: (x) => x.symbol, cell: (x) => [el("b", x.symbol), el("small", x.date)] },
        { key: "shares", label: "Shares sold", numeric: true, value: (x) => x.shares, cell: (x) => String(+x.shares.toFixed(4)) },
        { key: "pnl", label: "P/L (CAD)", numeric: true, priority: 1, value: (x) => x.pnl_cad, cell: (x) => change(x.pnl_cad, { suffix: "" }) },
      ],
    });
  }

  async function tradesView() {
    const all = await ctx.api("/journal");
    const tags = [...new Set(all.flatMap((t) => t.entry?.tags ?? []))].sort();
    const table = el("div"), chips = el("div", "", { className: "chips" });
    const draw = () => {
      chips.replaceChildren(...tags.map((t) => chip(t, { pressed: tag === t, onClick: () => { tag = tag === t ? null : t; draw(); chips.querySelector("[aria-pressed=true]")?.focus(); } })));
      table.replaceChildren(tradeTable(tag ? all.filter((t) => t.entry?.tags.includes(tag)) : all, "Trades",
        "No trades yet. Record an entry on a plan or a chart, or use Import for your broker's file."));
    };
    draw();
    return [chips, table];
  }

  /* ---------- one trade ---------- */
  async function detail(id) {
    const d = await ctx.api(`/journal/${id}`);
    const t = d.trade, e = t.entry ?? {}, c = t.currency ?? "";
    const stats = statStrip([
      { label: "Opened", value: t.opened, sub: t.closed ? `closed ${t.closed}` : `open, ${+t.open_shares.toFixed(4)} shares` },
      { label: "Average entry", value: cost(t.entry_cost), sub: `${c}, entry fees included${t.closed ? "" : ", shares still held"}` },
      { label: "Average exit", value: cost(t.avg_exit), sub: `${c}, before fees` },
      { label: "Realised P/L", value: change(t.realized_pnl, { suffix: ` ${c}`, missing: "Nothing sold" }), sub: t.realized_pnl_cad == null ? t.cad_reason : c === "CAD" ? null : change(t.realized_pnl_cad, { suffix: " CAD" }) },
      { label: "R multiple", value: r(t.r_multiple), sub: t.r_multiple == null ? t.r_reason : `measured against the plan stop` },
    ]);
    const fills = dataTable({
      label: "Executions", rows: d.executions, key: (x) => x.id,
      columns: [{ key: "date", label: "Date" }, { key: "side", label: "Type", priority: 1, cell: (x) => x.side === "entry" ? "Entry" : "Exit" },
        { key: "price", label: "Price", numeric: true, priority: 1, cell: (x) => price(x.price) },
        { key: "shares", label: "Shares", numeric: true, cell: (x) => String(x.shares) },
        { key: "fees", label: "Fees", numeric: true, cell: (x) => num(x.fees) },
        { key: "fx", label: "CAD rate", numeric: true, priority: 3, cell: (x) => x.currency === "CAD" ? "1" : x.fx_to_cad ? `${num(x.fx_to_cad, 4)} (${x.fx_date})` : "Missing" }],
    });
    const setup = input({ name: "setup", value: setupName(e.setup || t.setup), maxLength: 40, placeholder: "Pullback, Breakout" });
    const tagsBox = input({ name: "tags", value: (e.tags ?? []).join(", "), placeholder: "Comma separated" });
    const plan = select([{ value: "", label: "None" }, ...d.plans.map((p) => ({ value: p.id, label: `${setupName(p.setup) || "Plan"} at ${cost(p.entry)}, stop ${cost(p.stop)}` }))], d.plan?.id ?? "", { name: "plan_id" });
    const thesis = area("thesis", e.thesis), review = area("review", e.review);
    const status = el("p"); status.setAttribute("role", "status");
    const form = el("form", "", { className: "journal-form" });
    form.append(field("Plan", plan, { hint: "A plan supplies the stop used for R." }), field("Setup", setup), field("Why I took it", thesis),
      field("Review: what happened and what I learned", review), field("Tags", tagsBox), button("Save entry", { variant: "primary", type: "submit" }), status);
    form.onsubmit = async (ev) => {
      ev.preventDefault();
      const save = form.querySelector("[type=submit]"), typed = setup.value.trim();
      if (save.disabled) return;
      save.disabled = true;
      const known = ["pullback", "breakout", "other"].includes(typed.toLowerCase());
      try {
        await ctx.api(`/journal/${id}`, send("PUT", { plan_id: plan.value ? +plan.value : null, setup: known ? typed.toLowerCase() : typed, thesis: thesis.value,
          review: review.value, tags: tagsBox.value.split(",") }));
        await show(() => detail(id));
        const done = box.querySelector(".journal-form [role=status]"); if (done) say(done, "Saved.");
      } catch (err) { say(status, err.message, true); }
      save.disabled = false;
    };
    form.oninput = () => say(status, "");
    const shot = e.has_snapshot
      ? el("img", "", { src: `/api/journal/${id}/snapshot?at=${encodeURIComponent(e.updated_at)}`, alt: `Saved chart of ${t.symbol}`, className: "snapshot" })
      : emptyState("No chart snapshot yet. Open the chart and use Save chart snapshot to journal under My entries and exits.");
    const links = el("p");
    if (ctx.pages.has("chart")) links.append(link(`Open the ${t.symbol} chart`, ctx.href("chart", t.symbol)));
    if (links.firstChild) links.firstChild.className = "more";
    const cols = el("div", "", { className: "cols" });
    cols.append(section("Notes", {}, form), section("Chart snapshot", {}, shot, links, ...(e.updated_at ? [el("p", `Entry last saved ${when(e.updated_at)}`, { className: "muted small" })] : [])));
    return [el("h2", t.name ? `${t.symbol} · ${t.name}` : t.symbol), stats, cols, section("Entries and exits", {}, fills)];
  }

  /* ---------- statistics ---------- */
  function figures(s) {
    const money = (v) => change(v, { suffix: " CAD" });
    return statStrip([
      { label: "Closed trades", value: String(s.trades), sub: `${s.wins} won, ${s.losses} lost${s.breakeven ? `, ${s.breakeven} even` : ""}` },
      { label: "Win rate", value: s.win_rate == null ? "N/A" : `${num(s.win_rate, 0)}%` },
      { label: "Average R (expectancy)", value: r(s.avg_r), sub: s.avg_r == null ? "no trade has an R yet" : `over ${s.r_trades} ${s.r_trades === 1 ? "trade" : "trades"}` },
      { label: "Average win / loss (R)", value: `${r(s.avg_win_r)} / ${r(s.avg_loss_r)}` },
      { label: "Average win", value: money(s.avg_win_cad) },
      { label: "Average loss", value: money(s.avg_loss_cad) },
      { label: "Profit factor", value: s.profit_factor == null ? "N/A" : num(s.profit_factor, 2), sub: s.profit_factor == null ? s.reasons.profit_factor ?? "no CAD figures" : "gross wins / gross losses" },
      { label: "Realised P/L, closed trades", value: money(s.pnl_cad), sub: !s.open_realized_count ? null
        : s.open_realized_cad == null ? "Partial exits of open trades are not included"
          : `Not included: ${num(s.open_realized_cad)} CAD from partial exits of open trades` },
      { label: "Max drawdown", value: s.max_drawdown_cad == null ? "N/A" : `${num(s.max_drawdown_cad)} CAD`, sub: "fall from a peak of realised P/L" },
    ]);
  }

  async function statsView() {
    const d = await ctx.api("/journal/stats"), s = d.overall;
    if (!s.trades) return [emptyState("Statistics appear once a trade is closed.", { title: "No closed trades yet" })];
    const out = [
      ...(s.small_sample ? [notice(`Only ${s.trades} closed ${s.trades === 1 ? "trade" : "trades"}. These figures can change a lot with a few more; do not judge a setup on them yet.`, { tone: "info" })] : []),
      ...["r", "cad"].filter((k) => s.reasons[k]).map((k) => notice(s.reasons[k])),
      figures(s),
      ...(s.open_excluded ? [el("p", `${s.open_excluded} open ${s.open_excluded === 1 ? "trade is" : "trades are"} not included.`, { className: "muted small" })] : []),
    ];
    if (s.curve.length > 1) {
      chart = lineChart([{ name: "Cumulative realised P/L (CAD)", data: s.curve, color: "--equity" }], { height: 220, label: "Cumulative realised profit and loss in CAD" });
      out.push(section("Cumulative realised P/L, CAD", {}, chart));
    }
    out.push(section("By setup", { sub: "n is the sample size" }, dataTable({
      label: "Statistics by setup", rows: d.by_setup, key: (x) => x.setup,
      columns: [{ key: "setup", label: "Setup", cell: (x) => [el("b", setupName(x.setup)), el("small", x.small_sample ? "small sample" : "")], value: (x) => x.setup },
        { key: "n", label: "n", numeric: true, priority: 1, value: (x) => x.trades, cell: (x) => String(x.trades) },
        { key: "win", label: "Win rate", numeric: true, value: (x) => x.win_rate, cell: (x) => x.win_rate == null ? "N/A" : `${num(x.win_rate, 0)}%` },
        { key: "r", label: "Avg R", numeric: true, value: (x) => x.avg_r, cell: (x) => r(x.avg_r) },
        { key: "pf", label: "Profit factor", numeric: true, value: (x) => x.profit_factor, cell: (x) => x.profit_factor == null ? "N/A" : num(x.profit_factor, 2) },
        { key: "pnl", label: "P/L (CAD)", numeric: true, priority: 1, value: (x) => x.pnl_cad, cell: (x) => change(x.pnl_cad, { suffix: "" }) },
        { key: "dd", label: "Max drawdown", numeric: true, priority: 3, value: (x) => x.max_drawdown_cad, cell: (x) => x.max_drawdown_cad == null ? "N/A" : num(x.max_drawdown_cad) }],
    })));
    if (d.notes_without_trade.length) {
      const list = el("ul");
      list.append(...d.notes_without_trade.map((e) => el("li", `${e.symbol}: ${e.thesis || e.review || "chart snapshot"}`)));
      out.push(section("Notes whose trade is no longer separate or was deleted", {}, list));
    }
    return out;
  }

  /* ---------- weekly review ---------- */
  async function weeklyView() {
    const weeks = await ctx.api("/reviews");
    const holder = el("div");
    const draw = (week) => {
      const w = weeks.find((x) => x.week_start === week), s = w.stats;
      const prompts = [["went_well", "What went well?"], ["went_wrong", "What went wrong, and why?"], ["next_week", "What will I do differently next week?"]];
      const form = el("form", "", { className: "journal-form" }), status = el("p"); status.setAttribute("role", "status");
      form.append(...prompts.map(([name, label]) => field(label, area(name, w[name]))), button("Save review", { variant: "primary", type: "submit" }), status);
      form.onsubmit = async (e) => {
        e.preventDefault();
        const save = form.querySelector("[type=submit]");
        if (save.disabled) return;
        save.disabled = true;
        try {
          Object.assign(w, await ctx.api(`/reviews/${week}`, send("PUT", Object.fromEntries(new FormData(form)))));
          say(status, "Saved.");
        } catch (err) { say(status, err.message, true); }
        save.disabled = false;
      };
      form.oninput = () => say(status, "");
      holder.replaceChildren(
        statStrip([
          { label: "Trades closed", value: String(s.trades_closed), sub: `${s.wins} won, ${s.losses} lost` },
          { label: "Realised P/L, all exits", value: change(s.pnl_cad, { suffix: " CAD" }), sub: s.pnl_reason ?? "by exit date, partial exits included" },
          { label: "Average R, closed trades", value: r(s.avg_r), sub: s.avg_r == null ? s.reason : null },
          { label: "Opened", value: String(w.opened.length) },
        ]),
        section("Closed this week", {}, tradeTable(w.closed, "Closed this week", "Nothing closed this week.")),
        ...(w.partial_exits.length ? [section("Partial exits this week", { sub: "The trade stayed open past this week" }, partialTable(w.partial_exits))] : []),
        section("Opened this week", {}, tradeTable(w.opened, "Opened this week", "Nothing opened this week.")),
        section("Review", { sub: `${w.week_start} to ${w.week_end}` }, form));
    };
    const picker = select(weeks.map((w) => ({ value: w.week_start, label: `Week of ${w.week_start}${w.updated_at ? " (reviewed)" : ""}` })), weeks[0].week_start);
    picker.onchange = () => draw(picker.value);
    draw(weeks[0].week_start);
    const bar = el("div", "", { className: "toolbar" });
    bar.append(field("Week", picker));
    return [bar, holder];
  }

  /* ---------- import ---------- */
  async function importView() {
    const holder = el("div"), file = input({ type: "file", accept: ".csv,.txt,text/csv" });
    const mapping = { columns: {}, symbols: {} };
    let body = null, run = 0;
    const bar = el("div", "", { className: "toolbar" });
    bar.append(field("Broker activity export (CSV)", file, { hint: "Up to 2 MB. Nothing is saved until you press Import." }));
    file.onchange = async () => {
      const f = file.files[0];
      if (!f) return;
      mapping.columns = {}; mapping.symbols = {}; delete mapping.date_format; delete mapping.default_currency;
      if (f.size > 2 * 1024 * 1024) return holder.replaceChildren(notice("The file is larger than 2 MB. Export a shorter period.", { tone: "error" }));
      const data = await new Promise((done) => { const reader = new FileReader(); reader.onload = () => done(reader.result); reader.readAsDataURL(f); });
      body = { csv_base64: data.slice(data.indexOf(",") + 1), source: f.name.slice(0, 200) };
      preview();
    };

    async function preview() {
      const id = ++run;
      holder.replaceChildren(loading("Reading the file and checking tickers", 4));
      let p;
      try { p = await ctx.api("/import/preview", { ...send("POST", { ...body, mapping }), timeout: 120000 }); }
      catch (e) {
        if (id === run && e.message) holder.replaceChildren(e.status === 422  // the file itself is refused: retrying cannot help
          ? notice(e.message, { tone: "error" }) : errorState(e.message, { onRetry: preview }));
        return;
      }
      if (id === run) draw(p);
    }

    function draw(p) {
      const questions = el("div", "", { className: "toolbar import-questions" });
      const ask = (label, options, value, set) => {
        const s = select(options, value ?? "");
        s.onchange = () => { set(s.value); preview(); };
        questions.append(field(label, s));
      };
      if (p.needs.includes("date_format") || mapping.date_format) ask("How are dates written?", [{ value: "", label: "Choose" }, { value: "mdy", label: "Month/day/year" }, { value: "dmy", label: "Day/month/year" }], mapping.date_format, (v) => v ? mapping.date_format = v : delete mapping.date_format);
      if (p.needs.includes("default_currency") || mapping.default_currency) ask("Currency of rows that do not say", [{ value: "", label: "Choose" }, "CAD", "USD"], mapping.default_currency, (v) => v ? mapping.default_currency = v : delete mapping.default_currency);
      const names = { date: "Date", symbol: "Ticker", side: "Buy or sell", quantity: "Quantity", price: "Price", fees: "Fees", currency: "Currency", exchange: "Exchange", category: "Activity type", description: "Description" };
      const columns = el("details");
      columns.open = p.needs.includes("columns");
      const grid = el("div", "", { className: "toolbar import-questions" });
      for (const [key, label] of Object.entries(names)) {
        const s = select([{ value: "", label: "Not in file" }, ...p.headers.filter(Boolean)], p.columns[key] ?? "");
        s.onchange = () => { mapping.columns[key] = s.value; preview(); };
        grid.append(field(label, s));
      }
      columns.append(el("summary", "Columns used"), grid);
      const unknown = [...new Set(p.rows.filter((x) => x.execution && /not a known ticker|trades in/.test(x.reason ?? "")).map((x) => x.execution.raw_symbol))];
      const fixes = el("div", "", { className: "toolbar import-questions" });
      for (const raw of unknown) {
        const box_ = input({ value: mapping.symbols[raw] ?? "", placeholder: "Ticker, e.g. SHOP.TO" });
        box_.onchange = () => { box_.value.trim() ? mapping.symbols[raw] = box_.value.trim() : delete mapping.symbols[raw]; preview(); };
        fixes.append(field(`Ticker for "${raw}"`, box_));
      }
      const c = p.counts ?? { new: 0, duplicate: 0, rejected: 0, skipped: 0 };
      const label = { new: "Will import", duplicate: "Already recorded", rejected: "Cannot import", skipped: "Skipped" };
      const rows = dataTable({
        label: "Rows in the file", rows: p.rows, key: (x) => x.line, empty: "No data rows were found.",
        columns: [
          { key: "line", label: "Line", value: (x) => x.line, cell: (x) => [el("b", x.execution?.symbol ?? "Row"), el("small", `line ${x.line}`)] },
          { key: "status", label: "Result", priority: 1, value: (x) => x.status, cell: (x) => label[x.status] },
          { key: "date", label: "Date", cell: (x) => x.execution?.date ?? "N/A" },
          { key: "side", label: "Type", cell: (x) => x.execution ? (x.execution.side === "entry" ? "Entry" : "Exit") : "N/A" },
          { key: "shares", label: "Shares", numeric: true, cell: (x) => x.execution ? String(x.execution.shares) : "N/A" },
          { key: "price", label: "Price", numeric: true, cell: (x) => x.execution ? `${num(x.execution.price, priceDigits(x.execution.price))} ${x.execution.currency ?? ""}` : "N/A" },
          { key: "why", label: "Detail", wide: true, sortable: false, cell: (x) => x.reason ?? (x.execution ? `fees ${num(x.execution.fees)}` : x.raw) },
        ],
      });
      const status = el("div");
      const commit = button(`Import ${c.new} ${c.new === 1 ? "execution" : "executions"}`, { variant: "primary", disabled: !c.new || p.needs.length > 0, onClick: async () => {
        commit.disabled = true;
        try {
          const done = await ctx.api("/import", { ...send("POST", { ...body, mapping }), timeout: 120000 });
          ctx.bus.emit("trades:changed", {});
          ctx.api("/splits/check", { method: "POST" }).catch(() => {});
          status.replaceChildren(notice(`Imported ${done.imported}. Already recorded ${done.duplicates}, not importable ${done.rejected}, skipped ${done.skipped}.`, { tone: "info" }));
          const to = link("See the trades", ctx.href("journal")); to.className = "more";
          to.onclick = (e) => { e.preventDefault(); view = "trades"; tabs.set(view); history.replaceState(null, "", ctx.href("journal")); refresh(); };
          status.append(to);
        } catch (e) { status.replaceChildren(notice(e.message, { tone: "error" })); commit.disabled = false; }
      } });
      holder.replaceChildren(
        el("p", `Read as: ${p.layout}. ${p.rows.length} data ${p.rows.length === 1 ? "row" : "rows"}.`, { className: "muted small" }),
        ...(p.needs.includes("columns") ? [notice(`Choose the columns for: ${p.missing_columns.map((m) => names[m].toLowerCase()).join(", ")}.`)] : []),
        ...(p.needs.includes("date_format") ? [notice("The dates could be read two ways. Choose how they are written.")] : []),
        ...(p.needs.includes("default_currency") ? [notice("Some rows have no currency. Choose it so tickers can be matched.")] : []),
        questions, fixes, columns,
        statStrip(Object.entries(label).map(([k, l]) => ({ label: l, value: String(c[k]) }))),
        commit, status, rows);
    }

    return [
      notice("Column layouts for Questrade, Wealthsimple, IBKR, TD, RBC and Schwab were built from public header names. None has been checked against a real export, so compare the preview with your statement before importing.", { tone: "info" }),
      el("p", "Only share buys and sells in CAD or USD are imported. Dividends, deposits, options, currency conversions, short sales and split rows are listed and skipped.", { className: "muted small" }),
      bar, holder,
    ];
  }
}

// Trade plans and the risk of what is held. All figures come from the server.
import { send } from "../core/api.js";
import { el, link, loadStyle } from "../core/dom.js";
import { num, price, priceDigits, when } from "../core/format.js";
import { button, change, dataTable, dialog, emptyState, errorState, field, input, loading, notice, pageHeader, section, segmented, select, sheet, statStrip, statusBadge, toast } from "../core/ui.js";
import { executionForm, setupName, splitWarnings } from "../panels/trades.js";

export const title = "Plans and risk";
export const nav = "Plans";
export const group = "Trading";
export const icon = "plan";
export const styles = true;

let leave = () => {};
export function unmount() { leave(); leave = () => {}; }

const cost = (v) => v == null ? "N/A" : num(v, priceDigits(v));

export async function mount(root, { query }, ctx) {
  loadStyle("panels/trades");
  let view = query.view === "risk" ? "risk" : "plans", panel = null, loadId = 0;
  const box = el("div");
  const tabs = segmented([{ value: "plans", label: "Plans" }, { value: "risk", label: "Open positions and heat" }], view, (v) => { view = v; load(); }, { label: "View" });
  root.append(pageHeader("Plans and risk", { actions: button("New plan", { variant: "primary", icon: "plus", onClick: () => openForm() }) }), tabs, box);
  leave = () => panel?.close();

  async function load() {
    const id = ++loadId;
    box.replaceChildren(loading("Loading", 4));
    try {
      const nodes = view === "plans" ? await plansView() : await riskView();
      if (id === loadId) box.replaceChildren(...nodes);
    } catch (e) { if (id === loadId && !ctx.signal.aborted) box.replaceChildren(errorState(e.message, { onRetry: load })); }
  }

  /* ---------- plans ---------- */
  async function plansView() {
    const rows = await ctx.api("/plans");
    const table = dataTable({
      // The key also names the row's actions button, so it says which plan in words.
      label: "Trade plans", rows, key: (p) => `${p.symbol} plan, entry ${cost(p.entry)}, stop ${cost(p.stop)}`,
      empty: "No trade plans yet. Use New plan to set an entry, a stop and targets before you buy.",
      columns: [
        { key: "symbol", label: "Ticker", value: (p) => p.symbol, cell: (p) => [el("b", p.symbol), el("small", `${setupName(p.setup) || "No setup"}, ${p.status}`)] },
        { key: "entry", label: "Entry", numeric: true, priority: 1, value: (p) => p.entry, cell: (p) => `${cost(p.entry)} ${p.currency ?? ""}` },
        { key: "stop", label: "Stop", numeric: true, value: (p) => p.stop, cell: (p) => cost(p.stop) },
        { key: "rr", label: "Reward:risk", numeric: true, value: (p) => p.reward_to_risk[0], cell: (p) => p.reward_to_risk.length ? p.reward_to_risk.map((r) => num(r, 1)).join(" / ") : "No target" },
        { key: "shares", label: "Shares", numeric: true, value: (p) => p.shares_used, cell: (p) => p.shares_used == null ? "N/A" : String(p.shares_used) },
        { key: "risk_cad", label: "Risk (CAD)", numeric: true, value: (p) => p.risk_cad, cell: (p) => cost(p.risk_cad) },
        { key: "value_cad", label: "Value (CAD)", numeric: true, priority: 3, value: (p) => p.value_cad, cell: (p) => cost(p.value_cad) },
      ],
      actions: (p) => [
        { label: "Edit", icon: "plan", onSelect: () => openForm(p) },
        { label: "Record an entry or exit", icon: "plus", onSelect: () => record(p.symbol, { side: "entry", price: p.entry, shares: p.shares_used, planId: p.id }) },
        ...(ctx.pages.has("chart") ? [{ label: "Open chart", icon: "chart", href: ctx.href("chart", p.symbol) }] : []),
        { label: "Delete", icon: "trash", confirm: `Delete the ${p.symbol} plan? Recorded trades are kept.`, onSelect: () => remove(p) },
      ],
    });
    const unset = rows.length && rows[0].account_size == null;
    const warned = rows.filter((p) => p.warnings.length && p.status === "planned");
    return [
      ...(unset ? [settingsNotice("Account size is not set, so plans cannot be sized.")] : []),
      ...warned.map((p) => notice(p.warnings.map((w) => w.startsWith(`${p.symbol} `) ? w : `${p.symbol}: ${w}`).join(" "))),
      table,
    ];
  }

  function settingsNotice(text) {
    const n = notice(text);
    n.lastChild.append(" ", link("Open settings", ctx.href("settings")));
    return n;
  }

  async function remove(p) {
    try { await ctx.api(`/plans/${p.id}`, { method: "DELETE" }); toast("Plan deleted."); await load(); }
    catch (e) { toast(e.message, { tone: "error" }); }
  }

  async function record(symbol, values) {
    const form = executionForm(ctx, async () => { panel.close(); toast(`${symbol} recorded.`); await load(); });
    let plans = [];
    try { plans = (await ctx.api(`/plans?symbol=${encodeURIComponent(symbol)}`)).filter((p) => p.status !== "cancelled"); }
    catch { /* recording works without a plan list */ }
    form.set({ symbol, plans, ...values });
    panel = dialog({ title: `Record ${symbol}`, body: [el("p", "Enter the trade exactly as your broker filled it. Swingdesk does not place orders.", { className: "muted small" }), form] });
  }

  /* ---------- plan form ---------- */
  function openForm(plan, preset = {}) {
    const start = plan ?? preset;
    const form = el("form", "", { className: "plan-form" });
    const num_ = (name, value, props) => input({ name, type: "number", step: "any", inputMode: "decimal", value: value ?? "", ...props });
    const symbol = input({ name: "symbol", required: true, autocomplete: "off", spellcheck: false, value: start.symbol ?? "", placeholder: "AAPL or SHOP.TO" });
    const entry = num_("entry", start.entry, { required: true, min: 0.0001 });
    const stop = num_("stop", start.stop, { required: true, min: 0.0001 });
    const targets = input({ name: "targets", inputMode: "decimal", value: (start.targets ?? []).join(", "), placeholder: "Comma separated" });
    const shares = num_("shares", start.shares, { min: 0.0001, placeholder: "Calculated" });
    const setup = select([{ value: "", label: "None" }, { value: "pullback", label: "Pullback" }, { value: "breakout", label: "Breakout" }, { value: "other", label: "Other" }], "", { name: "setup" });
    if (start.setup && ![...setup.options].some((o) => o.value === start.setup)) setup.append(el("option", setupName(start.setup), { value: start.setup }));
    setup.value = start.setup ?? "";
    const status = select(["planned", "open", "closed", "cancelled"].map((s) => ({ value: s, label: setupName(s) })), start.status ?? "planned", { name: "status" });
    const notes = el("textarea", "", { name: "notes", maxLength: 4000 });
    notes.value = start.notes ?? "";
    const stops = el("div"), result = el("div"), earnings = el("div"), message = el("div");
    const save = button(plan ? "Save plan" : "Create plan", { variant: "primary", type: "submit" });
    form.append(field("Ticker", symbol), field("Setup", setup), field("Entry price", entry), field("Stop price", stop), stops,
      field("Targets", targets), field("Shares", shares, { hint: "Leave blank to use the size from your risk setting." }),
      ...(plan ? [field("Status", status)] : []), field("Notes", notes), earnings, result, message,
      save);

    let timer, seq = 0, contextFor = "";
    const targetList = () => targets.value.split(/[,; ]+/).filter(Boolean);

    async function preview() {
      const id = ++seq, sym = symbol.value.trim();
      if (!sym) { stops.replaceChildren(); earnings.replaceChildren(); result.replaceChildren(); return; }
      const key = `${sym}|${entry.value}`;
      if (key !== contextFor) {
        contextFor = key;
        ctx.api(`/plans/context?symbol=${encodeURIComponent(sym)}${+entry.value > 0 ? `&entry=${+entry.value}` : ""}`)
          .then((c) => { if (contextFor === key) showContext(c); })
          .catch((e) => { if (e.message && contextFor === key) stops.replaceChildren(notice(e.message, { tone: "error" })); });
      }
      if (!(+entry.value > 0 && +stop.value > 0)) { result.replaceChildren(el("p", "Enter an entry and a stop to see reward to risk and size.", { className: "muted small" })); return; }
      const q = new URLSearchParams({ symbol: sym, entry: entry.value, stop: stop.value, targets: targetList().join(",") });
      if (+shares.value > 0) q.set("shares", shares.value);
      try {
        const s = await ctx.api(`/plans/preview?${q}`);
        if (id === seq) showSizing(s);
      } catch (e) {
        // A refused ticker is already explained above; do not say it twice.
        if (id === seq && e.message) result.replaceChildren(...(stops.textContent === e.message ? [] : [notice(e.message, { tone: "error" })]));
      }
    }

    function showContext(c) {
      const nodes = [el("p", c.last == null ? c.reason ?? "No price available." : `Last completed close ${cost(c.last)} ${c.currency} on ${c.as_of}${c.status === "stale" ? " (stale)" : ""}.`, { className: "muted small" })];
      for (const s of c.stops) nodes.push(button(`Use ${cost(s.price)}: ${s.label}`, { onClick: () => { stop.value = s.price; preview(); } }),
        el("p", `Calculation, not advice: ${s.formula}`, { className: "muted small" }));
      stops.replaceChildren(...nodes);
      checkEarnings(c);
    }

    async function checkEarnings(c) {
      earnings.replaceChildren();
      let found;
      try { found = (await ctx.api(`/earnings?symbols=${encodeURIComponent(c.symbol)}`))[c.symbol]; }
      catch { found = null; }
      if (!found?.next) earnings.append(el("p", "No earnings date is available for this ticker. Check the company's calendar.", { className: "muted small" }));
      else if (found.next <= c.holding_until) earnings.append(notice(`Earnings ${found.estimated ? "estimated around" : "on"} ${found.next}, inside your ${c.holding_sessions} session holding period. The price can jump past a stop.`));
      else earnings.append(el("p", `Next earnings ${found.estimated ? "(estimated) " : ""}${found.next}, after your holding period.`, { className: "muted small" }));
    }

    function showSizing(s) {
      const a = s.account_currency;
      const rows = [
        { label: "Reward:risk", value: s.reward_to_risk.length ? s.reward_to_risk.map((r) => num(r, 2)).join(" / ") : "N/A", sub: s.reward_to_risk.length ? "per target" : "add a target" },
        { label: "Risk per share", value: `${cost(s.risk_per_share)} ${s.currency}` },
        { label: "Shares", value: s.shares_used == null ? "N/A" : String(s.shares_used), sub: s.suggested_shares == null ? null : `sized: ${s.suggested_shares} at ${s.risk_pct_setting}% risk` },
        { label: `Risk (${a})`, value: cost(s.risk_account), sub: s.risk_pct == null ? null : `${num(s.risk_pct, 2)}% of account` },
        { label: `Position value (${a})`, value: cost(s.value_account), sub: s.account_pct == null ? null : `${num(s.account_pct, 1)}% of account` },
      ];
      result.replaceChildren(statStrip(rows),
        ...(s.sizing_reason ? [s.account_size == null ? settingsNotice(s.sizing_reason) : notice(s.sizing_reason)] : []),
        ...s.warnings.map((w) => notice(w)),
        ...(s.fx_rate ? [el("p", `1 ${s.fx_currency} = ${num(s.fx_rate, 4)} CAD, Bank of Canada ${s.fx_date}. Fees are not included.`, { className: "muted small" })] : [el("p", "Fees are not included.", { className: "muted small" })]));
    }

    form.oninput = () => { message.replaceChildren(); clearTimeout(timer); timer = setTimeout(preview, 300); };
    form.onsubmit = async (e) => {
      e.preventDefault();
      if (save.disabled) return;
      message.replaceChildren();
      const goals = targetList().map(Number);
      if (goals.some((g) => !Number.isFinite(g))) return result.replaceChildren(notice("Targets must be numbers separated by commas.", { tone: "error" }));  // where the preview says it too
      const body = { symbol: symbol.value, setup: setup.value, entry: +entry.value, stop: +stop.value, targets: goals,
        shares: shares.value ? +shares.value : null, status: status.value, notes: notes.value };
      save.disabled = true;  // stays so after success: a second press must not make a second plan
      try {
        await ctx.api(plan ? `/plans/${plan.id}` : "/plans", send(plan ? "PUT" : "POST", body));
        panel.close(); toast("Plan saved.");
        view = "plans"; tabs.set(view); await load();
      } catch (err) { save.disabled = false; message.replaceChildren(notice(err.message, { tone: "error" })); }
    };
    panel = sheet({ title: plan ? `Edit ${plan.symbol} plan` : "New trade plan", body: form, onClose: () => clearTimeout(timer) });
    preview();
  }

  /* ---------- open positions ---------- */
  async function riskView() {
    const checked = await ctx.api("/splits/check", { method: "POST" }).catch((e) => ({ errors: [e.message] }));
    const h = await ctx.api("/heat");
    const a = h.account_currency;
    if (!h.positions.length) {
      return [emptyState("No open positions. Record an entry on a plan, on a chart, or import your broker's file from the journal.",
        { action: ctx.pages.has("journal") ? button("Import a CSV", { href: ctx.href("journal", null, { tab: "import" }) }) : null })];
    }
    const table = dataTable({
      label: "Open positions", rows: h.positions, key: (r) => r.symbol, href: ctx.pages.has("chart") ? (r) => ctx.href("chart", r.symbol) : undefined,
      columns: [
        { key: "symbol", label: "Ticker", value: (r) => r.symbol, cell: (r) => [el("b", r.symbol), el("small", `${+r.shares.toFixed(4)} shares`)] },
        { key: "pnl", label: "Unrealised (CAD)", numeric: true, priority: 1, value: (r) => r.unrealized_pnl_cad, cell: (r) => change(r.unrealized_pnl_cad, { suffix: "" }) },
        { key: "last", label: "Last", numeric: true, value: (r) => r.last, cell: (r) => r.last == null ? "N/A" : [`${cost(r.last)} ${r.currency} `, ...(r.status === "current" ? [] : [statusBadge(r.status)])] },
        { key: "cost", label: "Avg cost", numeric: true, priority: 3, value: (r) => r.avg_cost, cell: (r) => cost(r.avg_cost) },
        { key: "stop", label: "Stop", numeric: true, value: (r) => r.stop, cell: (r) => r.stop == null ? "None" : cost(r.stop) },
        { key: "value", label: `Value (${a})`, numeric: true, value: (r) => r.value_account, cell: (r) => cost(r.value_account) },
        { key: "risk", label: `Risk to stop (${a})`, numeric: true, value: (r) => r.risk_account, cell: (r) => r.risk_account == null ? "Unknown" : `${cost(r.risk_account)}${r.risk_pct == null ? "" : ` (${num(r.risk_pct, 1)}%)`}` },
        { key: "note", label: "Note", wide: true, sortable: false, cell: (r) => [r.reason, r.value_reason].filter((x, i, all) => x && all.indexOf(x) === i).join(". ") || "None" },
      ],
      actions: (r) => [
        { label: "Record an exit", icon: "flat", onSelect: () => record(r.symbol, { side: "exit", price: r.last, shares: r.shares, planId: r.plan_id }) },
        ...(ctx.pages.has("journal") ? [{ label: "Journal entry", icon: "journal", href: ctx.href("journal", String(r.opening_execution_id)) }] : []),
        ...(r.plan_id ? [] : [{ label: "Write a plan with a stop", icon: "plan", onSelect: () => openForm(null, { symbol: r.symbol, entry: +r.avg_cost.toFixed(4) }) }]),
      ],
    });
    const stats = statStrip([
      { label: `Open risk (${a})`, value: h.total_risk_account == null ? "Unknown" : `${h.unknown.length ? "At least " : ""}${cost(h.total_risk_account)}`, sub: h.total_risk_pct == null ? (h.account_size == null ? "account size not set" : "no known stops") : `${num(h.total_risk_pct, 2)}% of account` },
      { label: `Position value (${a})`, value: cost(h.total_value_account), sub: h.unvalued ? `${h.unvalued} not valued` : null },
      { label: "Open positions", value: String(h.positions.length), sub: h.unknown.length ? `${h.unknown.length} with unknown risk` : "all have a known risk" },
    ]);
    const sectors = dataTable({
      label: "Sector exposure", rows: h.sectors, key: (s) => s.sector, empty: "No position could be valued.",
      columns: [{ key: "sector", label: "Sector" },
        { key: "value", label: `Value (${a})`, numeric: true, priority: 1, value: (s) => s.value_account, cell: (s) => cost(s.value_account) },
        { key: "inv", label: "Of invested", numeric: true, value: (s) => s.pct_of_invested, cell: (s) => num(s.pct_of_invested, 0) + "%" },
        { key: "acct", label: "Of account", numeric: true, value: (s) => s.pct_of_account, cell: (s) => s.pct_of_account == null ? "N/A" : num(s.pct_of_account, 0) + "%" }],
    });
    const pairs = dataTable({
      label: "Correlation between holdings", rows: h.correlation, key: (c) => `${c.a} ${c.b}`,
      empty: "Correlation needs two open positions with downloaded prices.",
      columns: [{ key: "pair", label: "Pair", cell: (c) => `${c.a} and ${c.b}`, value: (c) => c.a },
        { key: "value", label: "Correlation", numeric: true, priority: 1, value: (c) => c.value, cell: (c) => c.value == null ? "N/A" : num(c.value, 2) },
        { key: "n", label: "Sessions", numeric: true, value: (c) => c.sessions, cell: (c) => c.reason ?? String(c.sessions) }],
    });
    const fetched = h.positions.map((r) => r.fetched_at).filter(Boolean).sort()[0];
    return [
      splitWarnings(ctx, h.split_issues, load),
      ...(checked.errors.length ? [notice(`Stock splits could not be checked, so a recent split may be missed. ${checked.errors.join("; ")}`)] : []),
      ...[...h.warnings, ...h.data_warnings].map((w) => notice(w)),
      ...(h.account_size == null ? [settingsNotice("Set your account size to see risk as a share of the account.")] : []),
      stats, table,
      el("p", [`Prices: Yahoo Finance, oldest fetched ${when(fetched)}.`, ...h.fx_rates.map((x) => `1 ${x.currency} = ${num(x.rate, 4)} CAD, Bank of Canada ${x.date}.`), "Risk is from the last price to the stop; a gap can lose more."].filter(Boolean).join(" "), { className: "muted small" }),
      el("div", "", { className: "cols" }),
    ].map((n) => { if (n.className === "cols") n.append(section("Sector exposure", {}, sectors), section("Correlation", { sub: "daily returns, last 60 shared sessions" }, pairs)); return n; });
  }

  await load();
  if (query.new && !ctx.signal.aborted) {
    const number = (v) => Number(v) > 0 ? Number(v) : undefined;
    openForm(null, { symbol: query.new.toUpperCase(), entry: number(query.entry), stop: number(query.stop), setup: query.setup });
    history.replaceState(null, "", ctx.href("plans"));
  }
}

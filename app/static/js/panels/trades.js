// The user's recorded entries and exits for the charted ticker. Also exports the pieces the plans
// and journal pages share: the record form and the split warnings.
import { send } from "../core/api.js";
import { el, link, say } from "../core/dom.js";
import { num, price, priceDigits } from "../core/format.js";
import { button, change, confirmDialog, dataTable, field, input, inlineConfirm, notice, section, select, statStrip } from "../core/ui.js";

export const slot = "side";
export const styles = true;

const today = () => new Date().toLocaleDateString("en-CA");  // YYYY-MM-DD in this device's zone
// Built-in setup names are stored in lower case and shown capitalised.
export const setupName = (s) => s ? s[0].toUpperCase() + s.slice(1) : "";
export const money = (v, currency) => v == null ? "N/A" : `${num(v)} ${currency}`;

/* A form that records one execution the user made with their broker. onSaved runs after a save.
   set({symbol, side, price, shares, planId, plans}) fills it. */
export function executionForm(ctx, onSaved) {
  const form = el("form", "", { className: "toolbar exec-form" });
  const msg = el("p", "", { className: "exec-msg" });
  msg.setAttribute("role", "status");
  const number = (name, min, props) => input({ name, type: "number", step: "any", min, inputMode: "decimal", ...props });
  const plan = select([{ value: "", label: "None" }], "", { name: "plan_id" });
  form.append(
    field("Type", select([{ value: "entry", label: "Entry (bought)" }, { value: "exit", label: "Exit (sold)" }], "entry", { name: "side" })),
    field("Date", input({ name: "date", type: "date", required: true, value: today(), max: today() })),
    field("Price", number("price", 0.0001, { required: true })),
    field("Shares", number("shares", 0.0001, { required: true })),
    field("Fees", number("fees", 0, { placeholder: "0" })),
    field("Plan", plan),
    button("Record", { type: "submit" }), msg);
  let symbol = null;
  // A result line must not stand beside a field that has since changed or been refused.
  form.oninput = () => say(msg, "");
  form.addEventListener("invalid", () => say(msg, ""), true);
  form.onsubmit = async (e) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(form)), submit = form.querySelector("[type=submit]");
    if (submit.disabled) return;
    submit.disabled = true;
    try {
      await ctx.api("/executions", send("POST", { symbol, side: f.side, date: f.date, price: +f.price,
        shares: +f.shares, fees: +f.fees || 0, plan_id: f.plan_id ? +f.plan_id : null }));
      form.elements.price.value = form.elements.shares.value = form.elements.fees.value = "";
      say(msg, "Recorded.");
      ctx.bus.emit("trades:changed", { symbol });
      await ctx.api("/splits/check", { method: "POST" }).catch(() => {});  // a new ticker needs its splits
      await onSaved?.();
    } catch (err) { say(msg, err.message, true); }
    submit.disabled = false;
  };
  form.set = (values) => {
    if (values.symbol && values.symbol !== symbol) { symbol = values.symbol; say(msg, ""); }
    if (values.plans) {
      const chosen = values.planId ?? plan.value;
      plan.replaceChildren(el("option", "None", { value: "" }),
        ...values.plans.map((p) => el("option", `${setupName(p.setup) || "Plan"} at ${num(p.entry, priceDigits(p.entry))}, stop ${num(p.stop, priceDigits(p.stop))}`, { value: p.id })));
      plan.value = [...plan.options].some((o) => o.value === String(chosen)) ? String(chosen) : "";
    }
    for (const name of ["side", "price", "shares"]) if (values[name] != null) form.elements[name].value = values[name];
  };
  return form;
}

// Recorded trades that a stock split may have put in the wrong units. Nothing changes without a yes.
export function splitWarnings(ctx, issues, onDone) {
  const box = el("div", "", { className: "splits" });
  const bySymbol = new Map();
  for (const i of issues) bySymbol.set(i.symbol, [...bySymbol.get(i.symbol) ?? [], i]);
  for (const [symbol, list] of bySymbol) {
    const split = list.filter((i) => i.status !== "far_price"), far = list.filter((i) => i.status === "far_price");
    const post = async (action, ids) => {
      try {
        await ctx.api(`/splits/${encodeURIComponent(symbol)}/${action}`, send("POST", { execution_ids: ids }));
        ctx.bus.emit("trades:changed", { symbol });
        await onDone();
      } catch (e) { box.append(notice(e.message, { tone: "error" })); }
    };
    const describe = (i) => `${i.date} ${i.side}: ${i.shares} at ${i.price} becomes ${i.new_shares} at ${i.new_price}`;
    if (split.length) {
      const ratios = split[0].splits.map((s) => `${s.ratio >= 1 ? `${+s.ratio.toFixed(4)}:1` : `1:${+(1 / s.ratio).toFixed(4)}`} on ${s.date}`).join(", ");
      const unclear = split.some((i) => i.status === "unclear");
      const lines = el("ul"); lines.append(...split.map((i) => el("li", describe(i) + (i.status === "unclear" ? " (could not be confirmed from the day's price range)" : ""))));
      const actions = el("div", "", { className: "toolbar" });
      box.append(notice(`${symbol} split ${ratios}. These records appear to be in the old share units, so profit, risk and chart markers for ${symbol} are wrong until you decide.`), lines, actions);
      actions.append(
        button(`Adjust ${split.length === 1 ? "this entry" : `these ${split.length} entries`}`, { onClick: async () => {
          if (await confirmDialog(`Restate ${split.length} ${symbol} ${split.length === 1 ? "record" : "records"} and their linked plans in post-split units. ${split.map(describe).join("; ")}.${unclear ? " Check the unconfirmed ones against your broker first." : ""}`, { label: "Adjust", title: "Adjust for split" })) await post("apply", split.map((i) => i.execution_id));
        } }),
        button("Already correct", { variant: "quiet", onClick: () => post("dismiss", split.map((i) => i.execution_id)) }));
    }
    for (const i of far) {
      const row = el("div", "", { className: "toolbar" });
      row.append(button("The price is right", { onClick: () => post("dismiss", [i.execution_id]) }));
      box.append(notice(`${symbol} ${i.date}: recorded at ${i.price}, but that day traded between ${num(i.low)} and ${num(i.high)}. Check for a typo, a split or the wrong ticker. To correct it, delete the record and enter it again.`), row);
    }
  }
  return box;
}

export function create(box, { ctx, reload, snapshot }) {
  let symbol = null, loadId = 0;
  const warnings = el("div"), position = el("div"), journalRow = el("div", "", { className: "toolbar" });
  const form = executionForm(ctx, async () => { await reload(); });
  const remove = async (e) => {
    try {
      await ctx.api(`/executions/${e.id}`, { method: "DELETE" });
      ctx.bus.emit("trades:changed", { symbol });
      await reload();
    } catch (err) { warnings.replaceChildren(notice(err.message, { tone: "error" })); }
  };
  const table = dataTable({
    label: "Entries and exits", key: (e) => e.id, empty: "No trades recorded for this ticker.",
    columns: [
      { key: "date", label: "Date" },
      { key: "side", label: "Type", priority: 1, cell: (e) => e.side === "entry" ? "Entry" : "Exit" },
      { key: "price", label: "Price", numeric: true, priority: 1, cell: (e) => price(e.price) },
      { key: "shares", label: "Shares", numeric: true, cell: (e) => String(e.shares) },
      { key: "fees", label: "Fees", numeric: true, priority: 3, cell: (e) => num(e.fees) },
      { key: "remove", label: "", numeric: true, sortable: false, cell: (e) => inlineConfirm("Delete", () => remove(e), { ariaLabel: `Delete ${e.side} on ${e.date}` }) }],
  });
  const outside = el("p", "", { className: "muted small" });
  box.append(...section("My entries and exits", {},
    el("p", "A record of trades you made with your broker. Swingdesk never places orders.", { className: "muted small" }),
    warnings, position, form, table, outside, journalRow).childNodes);
  box.setAttribute("aria-label", "My entries and exits");

  async function summary() {
    const id = ++loadId, wanted = symbol, q = encodeURIComponent(wanted);
    let held, trades, plans;
    try { [held, trades, plans] = await Promise.all([ctx.api("/positions"), ctx.api(`/journal?symbol=${q}`), ctx.api(`/plans?symbol=${q}`)]); }
    catch (e) { if (!ctx.signal.aborted && id === loadId) position.replaceChildren(notice(e.message, { tone: "error" })); return; }
    if (id !== loadId) return;
    form.set({ symbol: wanted, plans: plans.filter((p) => p.status === "planned" || p.status === "open") });
    warnings.replaceChildren(splitWarnings(ctx, held.split_issues.filter((i) => i.symbol === wanted), async () => { await reload(); }));
    const p = held.positions.find((x) => x.symbol === wanted);
    position.replaceChildren(...(!p ? [] : [statStrip([
      { label: "Open shares", value: String(+p.shares.toFixed(4)), sub: `average cost ${price(p.avg_cost, p.currency)}` },
      { label: "Unrealised", value: p.unrealized_pnl == null ? "N/A" : change(p.unrealized_pnl, { suffix: ` ${p.currency}` }), sub: p.unrealized_pnl == null ? p.value_reason : p.unrealized_pnl_cad == null ? p.value_reason : change(p.unrealized_pnl_cad, { suffix: " CAD" }) },
      { label: "Risk to stop", value: money(p.risk_account, held.account_currency), sub: p.risk_account == null ? p.reason : `stop ${price(p.stop, p.currency)}` },
    ])]));
    const trade = trades.find((t) => t.closed == null) ?? trades[0];
    journalRow.replaceChildren();
    if (trade) {
      const done = el("p", ""); done.setAttribute("role", "status");
      journalRow.append(button("Save chart snapshot to journal", { onClick: async (event) => {
        const save = event.currentTarget;
        if (save.disabled) return;
        save.disabled = true;
        say(done, "Saving");
        try {
          const blob = await snapshot();
          if (!blob) return say(done, "The chart is not drawn yet.", true);
          await ctx.api(`/journal/${trade.id}/snapshot`, { method: "PUT", body: blob, headers: { "Content-Type": "image/png" } });
          say(done, "Snapshot saved.");
        } catch (e) { say(done, e.message, true); }
        finally { save.disabled = false; }
      } }), link("Open journal entry", ctx.href("journal", String(trade.id))), done);
      journalRow.querySelector("a").className = "more";
    }
  }

  return {
    update({ meta, bars, executions }) {
      symbol = meta.symbol;
      form.set({ symbol });
      table.setRows(executions);
      const count = executions.filter((e) => e.date < bars[0].time || e.date > bars.at(-1).time).length;
      outside.textContent = count ? `${count} outside the loaded price history, so not drawn on the chart.` : "";
      summary();
    },
  };
}

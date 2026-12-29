// The user's recorded entries and exits for the charted ticker.
import { send } from "../core/api.js";
import { el, say } from "../core/dom.js";
import { price } from "../core/format.js";
import { button, dataTable, field, input, inlineConfirm, section, select } from "../core/ui.js";

export const slot = "side";
export const styles = true;

export function create(box, { ctx, reload }) {
  let symbol = null;
  const msg = el("div", "", { id: "exec-msg" });
  msg.setAttribute("role", "status");
  const form = el("form", "", { id: "exec-form", className: "toolbar" });
  const number = (name) => input({ name, type: "number", step: "any", min: 0.0001, required: true, inputMode: "decimal" });
  form.append(
    field("Type", select([{ value: "entry", label: "Entry" }, { value: "exit", label: "Exit" }], null, { name: "side" })),
    field("Date", input({ name: "date", type: "date", required: true })),
    field("Price", number("price")), field("Shares", number("shares")),
    button("Add", { type: "submit" }));

  const remove = async (e) => {
    try {
      await ctx.api(`/executions/${e.id}`, { method: "DELETE" });
      ctx.bus.emit("trades:changed", { symbol });
      await reload();
    } catch (err) { say(msg, err.message, true); }
  };
  const table = dataTable({
    label: "Entries and exits", key: (e) => e.id, empty: "No trades recorded for this ticker.",
    columns: [
      { key: "date", label: "Date" },
      { key: "side", label: "Type", priority: 1, cell: (e) => e.side === "entry" ? "Entry" : "Exit" },
      { key: "price", label: "Price", numeric: true, priority: 1, cell: (e) => price(e.price) },
      { key: "shares", label: "Shares", numeric: true, cell: (e) => String(e.shares) },
      { key: "remove", label: "", numeric: true, sortable: false, cell: (e) => inlineConfirm("Delete", () => remove(e), { ariaLabel: `Delete ${e.side} on ${e.date}` }) }],
  });
  const outside = el("p", "", { className: "muted small" });
  box.append(...section("My entries and exits", {},
    el("p", "A record of trades you made yourself. Swingdesk never places orders. After a split, re-enter older trades at split-adjusted prices.", { className: "muted small" }),
    form, msg, table, outside).childNodes);
  box.setAttribute("aria-label", "My entries and exits");

  form.onsubmit = async (e) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    try {
      await ctx.api("/executions", send("POST", { symbol, side: f.side, date: f.date, price: +f.price, shares: +f.shares }));
      e.target.reset(); say(msg, "Added.");
      ctx.bus.emit("trades:changed", { symbol });
      await reload();
    } catch (err) { say(msg, err.message, true); }
  };

  return {
    update({ meta, bars, executions }) {
      if (meta.symbol !== symbol) say(msg, "");
      symbol = meta.symbol;
      table.setRows(executions);
      const count = executions.filter((e) => e.date < bars[0].time || e.date > bars.at(-1).time).length;
      outside.textContent = count ? `${count} outside the loaded price history, so not drawn on the chart.` : "";
    },
  };
}

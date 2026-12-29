// The user's recorded entries and exits for the charted ticker.
import { send } from "../core/api.js";
import { build, el, say, table } from "../core/dom.js";
import { price } from "../core/format.js";

export const slot = "side";
export const styles = true;

const MARKUP = `
<h2>My entries and exits</h2>
<p class="muted small">A record of trades you made yourself. Swingdesk never places orders. After a split, re-enter older trades at split-adjusted prices.</p>
<form id="exec-form" class="row">
  <label>Type <select name="side"><option value="entry">Entry</option><option value="exit">Exit</option></select></label>
  <label>Date <input name="date" type="date" required></label>
  <label>Price <input name="price" type="number" step="any" min="0.0001" required></label>
  <label>Shares <input name="shares" type="number" step="any" min="0.0001" required></label>
  <button>Add</button>
</form>
<p id="exec-msg" role="status"></p>
<div id="exec-list"></div>`;

export function create(box, { ctx, reload }) {
  const $ = build(box, MARKUP);
  let symbol = null;
  $("exec-form").onsubmit = async (e) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    try {
      await ctx.api("/executions", send("POST", { symbol, side: f.side, date: f.date, price: +f.price, shares: +f.shares }));
      e.target.reset(); say($("exec-msg"), "Added.");
      ctx.bus.emit("trades:changed", { symbol });
      await reload();
    } catch (err) { say($("exec-msg"), err.message, true); }
  };

  return {
    update({ meta, bars, executions }) {
      if (meta.symbol !== symbol) say($("exec-msg"), "");
      symbol = meta.symbol;
      const outside = executions.filter((e) => e.date < bars[0].time || e.date > bars.at(-1).time).length;
      const rows = executions.map((e) => {
        const b = el("button", "Delete", { type: "button" });
        b.setAttribute("aria-label", `Delete ${e.side} on ${e.date}`);
        b.onclick = async () => {
          if (!confirm(`Delete this ${e.side} from ${e.date}?`)) return;
          try {
            await ctx.api(`/executions/${e.id}`, { method: "DELETE" });
            ctx.bus.emit("trades:changed", { symbol });
            await reload();
          } catch (err) { say($("exec-msg"), err.message, true); }
        };
        return [e.date, e.side === "entry" ? "Entry" : "Exit", price(e.price), String(e.shares), b];
      });
      $("exec-list").replaceChildren(rows.length ? table(["Date", "Type", "Price", "Shares", ""], rows) : el("p", "None recorded for this ticker.", { className: "muted" }));
      if (outside) $("exec-list").append(el("p", `${outside} outside the loaded price history, so not drawn on the chart.`, { className: "muted small" }));
    },
  };
}

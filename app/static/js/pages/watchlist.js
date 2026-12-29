import { send } from "../core/api.js";
import { build, el, say, table, tickerLink } from "../core/dom.js";
import { SETUP, fmt, price, when } from "../core/format.js";

export const title = "Watchlist";
export const nav = "Watchlist";
export const styles = true;

const COLS = [["change_1d", "1 day", "%"], ["change_20d", "20 sessions", "%"], ["rsi", "RSI", "n"], ["from_high", "From 52w high", "%"], ["rel_volume", "Volume ÷ avg", "x"], ["pe", "P/E", "x"], ["revenue_growth", "Rev. growth", "%"], ["market_cap", "Market cap", "money"]];
const trend = (r) => r.uptrend == null ? "N/A" : r.uptrend ? "▲ Up" : "– Not up";
const MARKUP = `
<h1>Watchlist</h1>
<form id="watch-form" class="row">
  <label class="sr" for="watch-symbol">Ticker</label>
  <input id="watch-symbol" placeholder="Add a ticker, e.g. SHOP.TO" autocomplete="off" spellcheck="false" required>
  <button>Add</button>
</form>
<p id="watch-msg" role="status"></p>
<div id="watch-table" class="scroll"></div>`;

export async function mount(root, params, ctx) {
  const $ = build(root, MARKUP);
  let run = 0;

  async function load() {
    const id = ++run, box = $("watch-table");
    let items;
    try { items = await ctx.api("/watchlist"); } catch (e) { return say($("watch-msg"), e.message, true); }
    if (id !== run) return;
    if (!items.length) return box.replaceChildren(el("p", "Your watchlist is empty. Add a ticker above, or use the button on a chart.", { className: "muted" }));
    const t = table(["Ticker", "Price", ...COLS.map((c) => c[1]), "Trend", "Setup", "Data", ""], items.map((i) => [tickerLink(i.symbol), "Loading…"]), true);
    box.replaceChildren(t);
    // One at a time: a slow or failing ticker never hides the others.
    for (const [n, item] of items.entries()) {
      const tr = t.tBodies[0].rows[n], remove = el("button", "Remove", { type: "button" });
      remove.setAttribute("aria-label", "Remove " + item.symbol);
      remove.onclick = async () => {
        try { await ctx.api("/watchlist/" + encodeURIComponent(item.symbol), { method: "DELETE" }); ctx.bus.emit("watchlist:changed", { symbol: item.symbol }); load(); }
        catch (e) { say($("watch-msg"), e.message, true); }
      };
      let cells;
      try {
        const r = await ctx.api("/row/" + encodeURIComponent(item.symbol));
        const name = el("span"); name.append(tickerLink(r.symbol), el("small", r.name ?? ""));
        const data = el("span", `${r.status === "stale" ? "⚠ Stale, " : ""}${r.as_of} close`); data.append(el("small", r.warning ?? `fetched ${when(r.fetched_at)}`));
        cells = [name, price(r.close, r.currency), ...COLS.map(([k, , u]) => fmt(r[k], u)), trend(r), r.setups.map((s) => SETUP[s]).join(", ") || "–", data, remove];
      } catch (e) { cells = [tickerLink(item.symbol), "N/A", ...COLS.map(() => "N/A"), "N/A", "N/A", e.message, remove]; }
      if (id !== run || ctx.signal.aborted) return;
      tr.replaceChildren(...cells.map((c) => { const td = el("td"); td.append(c); return td; }));
    }
  }

  $("watch-form").onsubmit = async (e) => {
    e.preventDefault();
    say($("watch-msg"), "Checking ticker…");
    try {
      const r = await ctx.api("/watchlist", send("POST", { symbol: $("watch-symbol").value }));
      e.target.reset(); say($("watch-msg"), `${r.symbol} added.`);
      ctx.bus.emit("watchlist:changed", { symbol: r.symbol }); load();
    } catch (err) { say($("watch-msg"), err.message, true); }
  };
  await load();
}

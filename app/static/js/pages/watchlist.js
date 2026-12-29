import { send } from "../core/api.js";
import { build, el, say } from "../core/dom.js";
import { SETUP, fmt, price, when } from "../core/format.js";
import { change, dataTable, errorState, loading, pageHeader, skeleton, statusBadge, toast } from "../core/ui.js";

export const title = "Watchlist";
export const nav = "Watchlist";
export const group = "Research";
export const icon = "list";

const COLS = [["change_1d", "1 day", "%", 1], ["change_20d", "20 sessions", "%", 2], ["rsi", "RSI", "n", 2], ["from_high", "From 52w high", "%", 3], ["rel_volume", "Volume ÷ avg", "x", 3], ["pe", "P/E", "x", 3], ["revenue_growth", "Rev. growth", "%", 3], ["market_cap", "Market cap", "money", 3]];
const trend = (r) => r.uptrend == null ? "N/A" : r.uptrend ? "Up" : "Not up";
const MARKUP = `
<div id="head"></div>
<form id="watch-form" class="toolbar">
  <div class="grow"><label class="sr" for="watch-symbol">Ticker</label>
    <input id="watch-symbol" placeholder="Add a ticker, e.g. SHOP.TO" autocomplete="off" spellcheck="false" required></div>
  <button class="btn-primary">Add</button>
</form>
<div id="watch-msg" role="status"></div>
<div id="watch-table"></div>`;

export async function mount(root, params, ctx) {
  const $ = build(root, MARKUP);
  $("head").append(pageHeader("Watchlist"));
  let run = 0, rows = [], table = null, sort = null;

  const cell = (show) => (row) => row.r ? show(row.r) : row.error ? "N/A" : skeleton();
  const make = () => dataTable({
    label: "Watchlist", rows, sort, onSort: (s) => sort = s, href: (r) => ctx.href("chart", r.symbol),
    empty: "Your watchlist is empty. Add a ticker above, or use the button on a chart.",
    actions: (row) => [{ label: "Remove", icon: "trash", onSelect: () => remove(row.symbol) }],
    columns: [
      { key: "symbol", label: "Ticker", value: (r) => r.symbol, cell: (r) => [el("b", r.symbol), el("small", r.r?.name ?? "")] },
      { key: "close", label: "Price", numeric: true, priority: 1, value: (r) => r.r?.close, cell: cell((r) => price(r.close, r.currency)) },
      ...COLS.map(([k, label, u, priority]) => ({ key: k, label, numeric: true, priority, value: (r) => r.r?.[k],
        cell: cell((r) => k === "change_1d" ? change(r[k], { digits: 1 }) : fmt(r[k], u)) })),
      { key: "uptrend", label: "Trend", priority: 3, value: (r) => r.r && trend(r.r), cell: cell(trend) },
      { key: "setups", label: "Setup", value: (r) => r.r?.setups.join(), cell: cell((r) => r.setups.map((s) => SETUP[s]).join(", ") || "None") },
      { key: "as_of", label: "Data", wide: true, value: (r) => r.r?.as_of, cell: (row) => {
        if (row.error) return el("span", row.error);
        if (!row.r) return skeleton();
        const r = row.r, box = el("span", `${r.as_of} close `);
        if (r.status === "stale") box.append(statusBadge("stale"));
        box.append(el("small", r.warning ?? `fetched ${when(r.fetched_at)}`));
        return box;
      } }],
  });

  async function remove(symbol) {
    try {
      await ctx.api("/watchlist/" + encodeURIComponent(symbol), { method: "DELETE" });
      ctx.bus.emit("watchlist:changed", { symbol });
      rows = rows.filter((r) => r.symbol !== symbol);
      table.setRows(rows);
      toast(`${symbol} removed.`);
    } catch (e) { say($("watch-msg"), e.message, true); }
  }

  async function load() {
    const id = ++run, box = $("watch-table");
    if (!table) box.replaceChildren(loading("Loading watchlist", 5));
    let items;
    try { items = await ctx.api("/watchlist"); }
    catch (e) {
      if (id !== run || ctx.signal.aborted) return;
      table = null; return box.replaceChildren(errorState(e.message, { onRetry: load }));
    }
    if (id !== run) return;
    const known = new Map(rows.map((r) => [r.symbol, r]));
    rows = items.map((i) => known.get(i.symbol) ?? { symbol: i.symbol });
    if (table) table.setRows(rows);
    else box.replaceChildren(table = make());
    // One at a time: a slow or failing ticker never hides the others.
    for (const { symbol } of rows.filter((r) => !r.r)) {
      let result;
      try { result = { r: await ctx.api("/row/" + encodeURIComponent(symbol)) }; }
      catch (e) { result = { error: e.message }; }
      if (id !== run || ctx.signal.aborted) return;
      rows = rows.map((r) => r.symbol === symbol ? { symbol, ...result } : r);
      table.setRows(rows);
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

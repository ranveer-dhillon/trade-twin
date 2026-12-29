// A summary that links into the other pages.
import { build, el, link, say, tickerLink } from "../core/dom.js";
import { SETUP, fmt, num, price, when } from "../core/format.js";
import { change, dataTable, emptyState, errorState, loading, pageHeader, section, skeleton, stat, statusBadge } from "../core/ui.js";

export const title = "Home";
export const nav = "Home";
export const group = "Market";
export const icon = "home";
export const styles = true;

const INDEXES = [["^GSPC", "S&P 500"], ["^GSPTSE", "S&P/TSX Composite"], ["^IXIC", "Nasdaq Composite"], ["^VIX", "VIX"]];
const SHOWN = 6, WATCHED = 8;
// The full message is shown once at the top; each figure or row stays short.
const brief = (e) => e.status ? e.message : "Unavailable";
const symbolCell = (r) => [el("b", r.symbol), el("small", r.name ?? "")];
const more = (text, to) => { const a = link(text, to); a.className = "more"; return a; };

const MARKUP = `
<div id="head"></div>
<form id="home-search" class="toolbar">
  <div class="grow"><label class="sr" for="home-ticker">Ticker</label>
    <input id="home-ticker" placeholder="Go to a ticker, e.g. SHOP.TO" autocomplete="off" spellcheck="false" required></div>
  <button class="btn-primary">Open chart</button>
</form>
<div id="home-msg" role="status"></div>
<div id="home-indexes" class="stats"></div>
<div class="home-cols">
  <div id="home-left"></div>
  <div id="home-right"></div>
</div>`;

export function mount(root, params, ctx) {
  const $ = build(root, MARKUP);
  const markets = el("span", "", { className: "muted small" });
  $("head").append(pageHeader("Home", { actions: markets }));
  const setups = el("div"), watch = el("div"), trades = el("div");
  $("home-left").append(section("Setups at the last close", {}, setups));
  $("home-right").append(section("Watchlist", {}, watch), section("Recent trades", {}, trades));
  $("home-search").onsubmit = (e) => { e.preventDefault(); ctx.navigate("chart", $("home-ticker").value.trim()); };
  const failed = (e) => { if (!e.status && e.message) say($("home-msg"), e.message, true); };
  loadIndexes($, ctx, failed); loadSummary(ctx, markets, setups, trades); loadWatch(ctx, watch, failed);
}

async function loadIndexes($, ctx, failed) {
  const box = (symbol, props) => stat({ href: ctx.href("chart", symbol), ...props });
  const cells = INDEXES.map(([symbol, name]) => box(symbol, { label: name, value: skeleton() }));
  $("home-indexes").replaceChildren(...cells);
  for (const [i, [symbol, name]] of INDEXES.entries()) {
    let next;
    try {
      const q = await ctx.api("/quote/" + encodeURIComponent(symbol));
      const sub = el("span", `${q.as_of} close `);
      if (q.status === "stale") sub.append(statusBadge("stale"));
      next = box(symbol, { label: name, value: num(q.close), change: q.change_1d ?? null, sub });
      next.title = `Yahoo Finance via ${q.provider}, fetched ${when(q.fetched_at)}`;
    } catch (e) { failed(e); next = box(symbol, { label: name, value: "N/A", sub: brief(e) }); }
    if (ctx.signal.aborted) return;
    cells[i].replaceWith(next); cells[i] = next;
  }
}

async function loadSummary(ctx, markets, setups, trades) {
  setups.replaceChildren(loading("Loading setups", 4)); trades.replaceChildren(loading("Loading trades", 2));
  let h;
  try { h = await ctx.api("/home"); }
  catch (e) {
    if (ctx.signal.aborted) return;
    const retry = () => loadSummary(ctx, markets, setups, trades);
    setups.replaceChildren(errorState(e.message, { onRetry: retry })); trades.replaceChildren(errorState(e.message, { onRetry: retry }));
    return;
  }
  markets.textContent = h.markets.map((m) => `${m.name} ${m.open ? "open, closes" : "closed, opens"} ${when(m.changes_at)}`).join(" · ");

  const d = h.data, out = [];
  const current = d.downloaded - d.stale;
  const status = el("p", `Checked ${current} of ${d.universe} stocks with current prices. `, { className: "muted small" });
  if (current < d.universe) status.append(link("Download latest data", ctx.href("screener")));
  out.push(status);
  if (current) for (const kind of ["breakout", "pullback"]) {
    const rows = h.setups[kind];
    out.push(el("h3", `${SETUP[kind]}s (${rows.length})`));
    if (!rows.length) { out.push(emptyState(`No ${SETUP[kind].toLowerCase()} setups at the last close.`)); continue; }
    out.push(dataTable({
      label: `${SETUP[kind]} setups`, rows: rows.slice(0, SHOWN), href: (r) => ctx.href("chart", r.symbol),
      columns: [
        { key: "symbol", label: "Ticker", cell: symbolCell, value: (r) => r.symbol },
        { key: "close", label: "Price", numeric: true, priority: 1, cell: (r) => price(r.close, r.currency), value: (r) => r.close },
        { key: "change_1d", label: "1 day", numeric: true, priority: 1, cell: (r) => change(r.change_1d, { digits: 1 }), value: (r) => r.change_1d },
        { key: "rsi", label: "RSI", numeric: true, cell: (r) => fmt(r.rsi, "n"), value: (r) => r.rsi },
        { key: "rel_volume", label: "Volume ÷ avg", numeric: true, cell: (r) => fmt(r.rel_volume, "x"), value: (r) => r.rel_volume }],
    }));
    if (rows.length > SHOWN) { const p = el("p", "", { className: "small muted" }); p.append(more(`${SHOWN} most traded of ${rows.length}. See all in the scanner`, ctx.href("screener"))); out.push(p); }
  }
  out.push(el("p", "Candidates to research, not recommendations. The rules are not backtested yet.", { className: "muted small" }));
  setups.replaceChildren(...out);

  trades.replaceChildren(dataTable({
    label: "Recent trades", rows: h.trades, key: (t) => t.id, href: (t) => ctx.href("chart", t.symbol),
    empty: "No trades recorded yet. Record entries and exits below any chart.",
    columns: [
      { key: "symbol", label: "Ticker", cell: (t) => t.symbol },
      { key: "date", label: "Date" },
      { key: "side", label: "Type", cell: (t) => t.side === "entry" ? "Entry" : "Exit" },
      { key: "price", label: "Price", numeric: true, priority: 1, cell: (t) => price(t.price) },
      { key: "shares", label: "Shares", numeric: true, cell: (t) => String(t.shares) }],
  }));
}

async function loadWatch(ctx, box, failed) {
  box.replaceChildren(loading("Loading watchlist", 3));
  let items;
  try { items = await ctx.api("/watchlist"); }
  catch (e) {
    if (ctx.signal.aborted) return;
    failed(e); return box.replaceChildren(errorState(brief(e), { onRetry: () => loadWatch(ctx, box, failed) }));
  }
  if (!items.length) return box.replaceChildren(emptyState("No tickers on your watchlist yet.", { action: more("Add tickers", ctx.href("watchlist")) }));
  const rows = items.slice(0, WATCHED).map((i) => ({ symbol: i.symbol }));
  const cell = (show) => (row) => row.r ? show(row.r) : row.error ? "N/A" : skeleton();
  const table = dataTable({
    label: "Watchlist", rows, href: (r) => ctx.href("chart", r.symbol),
    columns: [
      { key: "symbol", label: "Ticker", cell: (r) => [el("b", r.symbol), el("small", r.error ?? (r.r ? `${r.r.as_of} close` : ""))] },
      { key: "close", label: "Price", numeric: true, priority: 1, value: (r) => r.r?.close, cell: cell((r) => {
        const box = el("span", price(r.close, r.currency));
        if (r.status === "stale") { box.append(el("br"), statusBadge("stale")); }
        return box;
      }) },
      { key: "change_1d", label: "1 day", numeric: true, priority: 1, value: (r) => r.r?.change_1d, cell: cell((r) => change(r.change_1d, { digits: 1 })) },
      { key: "setups", label: "Setup", value: (r) => r.r?.setups.join(), cell: cell((r) => r.setups.map((s) => SETUP[s]).join(", ") || "None") }],
  });
  box.replaceChildren(table);
  if (items.length > WATCHED) box.append(more(`See all ${items.length}`, ctx.href("watchlist")));
  for (const row of rows) {
    try { row.r = await ctx.api("/row/" + encodeURIComponent(row.symbol)); }
    catch (e) { failed(e); row.error = brief(e); }
    if (ctx.signal.aborted) return;
    table.setRows(rows);
  }
}

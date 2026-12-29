// A summary that links into the other pages.
import { build, el, link, say, table, tickerLink } from "../core/dom.js";
import { SETUP, fmt, move, num, price, when } from "../core/format.js";

export const title = "Home";
export const nav = "Home";
export const styles = true;

const INDEXES = [["^GSPC", "S&P 500"], ["^GSPTSE", "S&P/TSX Composite"], ["^IXIC", "Nasdaq Composite"], ["^VIX", "VIX"]];
const SHOWN = 6, WATCHED = 8;
const muted = (text) => el("p", text, { className: "muted" });
// The full message is shown once at the top; each tile or row stays short.
const brief = (e) => e.status ? e.message : "Unavailable";

const MARKUP = `
<div class="title-row"><h1>Home</h1><span id="home-markets" class="muted"></span></div>
<form id="home-search" class="row">
  <label class="sr" for="home-ticker">Ticker</label>
  <input id="home-ticker" placeholder="Go to a ticker, e.g. SHOP.TO" autocomplete="off" spellcheck="false" required>
  <button>Open chart</button>
</form>
<p id="home-msg" role="status"></p>
<div id="home-indexes" class="tiles"></div>
<div class="cols">
  <section aria-labelledby="home-setups-h"><h2 id="home-setups-h">Setups at the last close</h2><div id="home-setups"></div></section>
  <div>
    <section aria-labelledby="home-watch-h"><h2 id="home-watch-h">Watchlist</h2><div id="home-watch" class="scroll"></div></section>
    <section aria-labelledby="home-trades-h"><h2 id="home-trades-h">Recent trades</h2><div id="home-trades" class="scroll"></div></section>
  </div>
</div>`;

export function mount(root, params, ctx) {
  const $ = build(root, MARKUP);
  $("home-search").onsubmit = (e) => { e.preventDefault(); ctx.navigate("chart", $("home-ticker").value.trim()); };
  const failed = (e) => { if (!e.status && e.message) say($("home-msg"), e.message, true); };
  loadIndexes($, ctx, failed); loadSummary($, ctx); loadWatch($, ctx, failed);
}

async function loadIndexes($, ctx, failed) {
  const tiles = INDEXES.map(([symbol, name]) => {
    const t = el("a", "", { className: "tile", href: ctx.href("chart", symbol) });
    t.append(el("span", name), el("b", "…")); return t;
  });
  $("home-indexes").replaceChildren(...tiles);
  for (const [i, [symbol, name]] of INDEXES.entries()) {
    let parts;
    try {
      const q = await ctx.api("/quote/" + encodeURIComponent(symbol));
      parts = [el("b", num(q.close)), el("span", move(q.change_1d)), el("small", `${q.status === "stale" ? "⚠ Stale, " : ""}${q.as_of} close`)];
      tiles[i].title = `Yahoo Finance via ${q.provider}, fetched ${when(q.fetched_at)}`;
    } catch (e) { failed(e); parts = [el("b", "N/A"), el("small", brief(e))]; }
    if (ctx.signal.aborted) return;
    tiles[i].replaceChildren(el("span", name), ...parts);
  }
}

async function loadSummary($, ctx) {
  let h;
  try { h = await ctx.api("/home"); } catch (e) { return say($("home-msg"), e.message, true); }
  $("home-markets").textContent = h.markets.map((m) => `${m.name} ${m.open ? "open, closes" : "closed, opens"} ${when(m.changes_at)}`).join(" · ");

  const d = h.data, out = [];
  const current = d.downloaded - d.stale;
  const status = el("p", `Checked ${current} of ${d.universe} stocks with current prices. `, { className: "muted small" });
  if (current < d.universe) status.append(link("Download latest data", ctx.href("screener")));
  out.push(status);
  if (current) for (const kind of ["breakout", "pullback"]) {
    const rows = h.setups[kind];
    out.push(el("h3", `${SETUP[kind]}s (${rows.length})`));
    if (!rows.length) { out.push(muted("None.")); continue; }
    const wrap = el("div", "", { className: "scroll" });
    wrap.append(table(["Ticker", "Price", "1 day", "RSI", "Volume ÷ avg"], rows.slice(0, SHOWN).map((r) => {
      const name = el("span"); name.append(tickerLink(r.symbol), el("small", r.name ?? ""));
      return [name, price(r.close, r.currency), fmt(r.change_1d, "%"), fmt(r.rsi, "n"), fmt(r.rel_volume, "x")];
    }), true));
    out.push(wrap);
    if (rows.length > SHOWN) { const p = el("p", `${SHOWN} most traded of ${rows.length}. `, { className: "small muted" }); p.append(link("See all in the screener", ctx.href("screener"))); out.push(p); }
  }
  out.push(el("p", "Candidates to research, not recommendations. The rules are not backtested yet.", { className: "muted small" }));
  $("home-setups").replaceChildren(...out);

  $("home-trades").replaceChildren(h.trades.length
    ? table(["Ticker", "Date", "Type", "Price", "Shares"], h.trades.map((t) => [tickerLink(t.symbol), t.date, t.side === "entry" ? "Entry" : "Exit", price(t.price), String(t.shares)]), true)
    : muted("None yet. Record entries and exits below any chart."));
}

async function loadWatch($, ctx, failed) {
  const box = $("home-watch");
  let items;
  try { items = await ctx.api("/watchlist"); } catch (e) { failed(e); return box.replaceChildren(el("p", brief(e), { className: "error" })); }
  if (!items.length) { const p = muted("Empty. "); p.append(link("Add tickers", ctx.href("watchlist"))); return box.replaceChildren(p); }
  const shown = items.slice(0, WATCHED);
  const t = table(["Ticker", "Price", "1 day", "Setup"], shown.map((i) => [tickerLink(i.symbol), "…", "", ""]), true);
  box.replaceChildren(t);
  if (items.length > WATCHED) { const p = el("p", "", { className: "small" }); p.append(link(`See all ${items.length}`, ctx.href("watchlist"))); box.append(p); }
  for (const [n, item] of shown.entries()) {
    let cells;
    try {
      const r = await ctx.api("/row/" + encodeURIComponent(item.symbol));
      const last = el("span", price(r.close, r.currency)); last.append(el("small", `${r.status === "stale" ? "⚠ Stale, " : ""}${r.as_of} close`));
      cells = [last, fmt(r.change_1d, "%"), r.setups.map((s) => SETUP[s]).join(", ") || "–"];
    } catch (e) { failed(e); cells = ["N/A", "N/A", brief(e)]; }
    if (ctx.signal.aborted) return;
    cells.forEach((c, i) => t.tBodies[0].rows[n].cells[i + 1].replaceChildren(c));
  }
}

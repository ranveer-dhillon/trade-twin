// Home page: a summary that links into the other pages.
import { $, SETUP, api, el, fmt, num, openChart, priceDigits, say, table, tickerLink, when } from "./util.js";

const INDEXES = [["^GSPC", "S&P 500"], ["^GSPTSE", "S&P/TSX Composite"], ["^IXIC", "Nasdaq Composite"], ["^VIX", "VIX"]];
const SHOWN = 6, WATCHED = 8;
const move = (v) => v == null ? "N/A" : `${v > 0 ? "▲ +" : v < 0 ? "▼ " : ""}${num(v)}%`;
const muted = (text) => el("p", text, { className: "muted" });
const link = (text, href) => el("a", text, { href });
let run = 0;

$("home-search").onsubmit = (e) => { e.preventDefault(); openChart($("home-ticker").value.trim()); e.target.reset(); };

export function loadHome() {
  const id = ++run, live = () => id === run;
  say("home-msg", "");
  loadIndexes(live); loadSummary(live); loadWatch(live);
}

async function loadIndexes(live) {
  const tiles = INDEXES.map(([symbol, name]) => {
    const t = el("a", "", { className: "tile", href: "#chart/" + encodeURIComponent(symbol) });
    t.append(el("span", name), el("b", "…")); return t;
  });
  $("home-indexes").replaceChildren(...tiles);
  for (const [i, [symbol, name]] of INDEXES.entries()) {
    let parts;
    try {
      const q = await api("/quote/" + encodeURIComponent(symbol));
      parts = [el("b", num(q.close)), el("span", move(q.change_1d)), el("small", `${q.status === "stale" ? "⚠ Stale, " : ""}${q.as_of} close`)];
      tiles[i].title = `Yahoo Finance via ${q.provider}, fetched ${when(q.fetched_at)}`;
    } catch (e) { parts = [el("b", "N/A"), el("small", e.message)]; }
    if (!live()) return;
    tiles[i].replaceChildren(el("span", name), ...parts);
  }
}

async function loadSummary(live) {
  let h;
  try { h = await api("/home"); } catch (e) { if (live()) say("home-msg", e.message, true); return; }
  if (!live()) return;
  $("home-markets").textContent = h.markets.map((m) => `${m.name} ${m.open ? "open, closes" : "closed, opens"} ${when(m.changes_at)}`).join(" · ");

  const d = h.data, box = $("home-setups"), out = [];
  const current = d.downloaded - d.stale;
  const status = el("p", `Checked ${current} of ${d.universe} stocks with current prices. `, { className: "muted small" });
  if (current < d.universe) status.append(link("Download latest data", "#screener"));
  out.push(status);
  if (current) for (const kind of ["breakout", "pullback"]) {
    const rows = h.setups[kind];
    out.push(el("h3", `${SETUP[kind]}s (${rows.length})`));
    if (!rows.length) { out.push(muted("None.")); continue; }
    const wrap = el("div", "", { className: "scroll" });
    wrap.append(table(["Ticker", "Price", "1 day", "RSI", "Volume ÷ avg"], rows.slice(0, SHOWN).map((r) => {
      const name = el("span"); name.append(tickerLink(r.symbol), el("small", r.name ?? ""));
      return [name, `${num(r.close, priceDigits(r.close))} ${r.currency ?? ""}`, fmt(r.change_1d, "%"), fmt(r.rsi, "n"), fmt(r.rel_volume, "x")];
    }), true));
    out.push(wrap);
    if (rows.length > SHOWN) { const p = el("p", `${SHOWN} most traded of ${rows.length}. `, { className: "small muted" }); p.append(link("See all in the screener", "#screener")); out.push(p); }
  }
  out.push(el("p", "Candidates to research, not recommendations. The rules are not backtested yet.", { className: "muted small" }));
  box.replaceChildren(...out);

  $("home-trades").replaceChildren(h.trades.length
    ? table(["Ticker", "Date", "Type", "Price", "Shares"], h.trades.map((t) => [tickerLink(t.symbol), t.date, t.side === "entry" ? "Entry" : "Exit", num(t.price, priceDigits(t.price)), String(t.shares)]), true)
    : muted("None yet. Record entries and exits below any chart."));
}

async function loadWatch(live) {
  const box = $("home-watch");
  let items;
  try { items = await api("/watchlist"); } catch (e) { if (live()) box.replaceChildren(el("p", e.message, { className: "error" })); return; }
  if (!live()) return;
  if (!items.length) { const p = muted("Empty. "); p.append(link("Add tickers", "#watchlist")); return box.replaceChildren(p); }
  const shown = items.slice(0, WATCHED);
  const t = table(["Ticker", "Price", "1 day", "Setup"], shown.map((i) => [tickerLink(i.symbol), "…", "", ""]), true);
  box.replaceChildren(t);
  if (items.length > WATCHED) { const p = el("p", "", { className: "small" }); p.append(link(`See all ${items.length}`, "#watchlist")); box.append(p); }
  for (const [n, item] of shown.entries()) {
    let cells;
    try {
      const r = await api("/row/" + encodeURIComponent(item.symbol));
      const price = el("span", `${num(r.close, priceDigits(r.close))} ${r.currency ?? ""}`); price.append(el("small", `${r.status === "stale" ? "⚠ Stale, " : ""}${r.as_of} close`));
      cells = [price, fmt(r.change_1d, "%"), r.setups.map((s) => SETUP[s]).join(", ") || "–"];
    } catch (e) { cells = ["N/A", "N/A", e.message]; }
    if (!live()) return;
    cells.forEach((c, i) => t.tBodies[0].rows[n].cells[i + 1].replaceChildren(c));
  }
}

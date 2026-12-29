// The market overview from one call, and the morning brief on demand.
import { build, el, link, loadStyle, tickerLink } from "../core/dom.js";
import { SETUP, fmt, num, price, priceDigits, when } from "../core/format.js";
import { button, change, dataTable, emptyState, errorState, loading, notice, pageHeader, section, stat, statusBadge } from "../core/ui.js";
import { headlineList } from "../panels/news.js";

export const title = "Home";
export const nav = "Home";
export const group = "Market";
export const icon = "home";
export const styles = true;

const SHOWN = 6;
const symbolCell = (r) => [el("b", r.symbol), el("small", r.name ?? "")];
const more = (text, to) => { const a = link(text, to); a.className = "more"; return a; };
const toData = (ctx) => more("Download all lists on the Data page", ctx.href("data"));
const muted = (text) => el("p", text, { className: "muted small" });
const exchangeTime = (at, zone) => new Date(at).toLocaleString("en-CA", { weekday: "short", hour: "numeric", minute: "2-digit", timeZone: zone, timeZoneName: "short" });
const marketText = (m) => `${m.name} ${m.open ? "open, closes" : "closed, opens"} ${exchangeTime(m.changes_at, m.zone)} (${when(m.changes_at)} here)`;

const MARKUP = `
<div id="head"></div>
<div id="markets" class="muted small"></div>
<div id="brief"></div>
<form id="home-search" class="toolbar">
  <div class="grow"><label class="sr" for="home-ticker">Ticker</label>
    <input id="home-ticker" placeholder="Go to a ticker, e.g. SHOP.TO" autocomplete="off" spellcheck="false" required></div>
  <button class="btn-primary">Open chart</button>
</form>
<div id="overview"></div>`;

const quoteStat = (q, ctx) => {
  const sub = el("span", q.value == null ? q.reason : `${q.as_of} close `);
  if (q.status === "stale") sub.append(statusBadge("stale"));
  const trend = ["sma50", "sma200"].filter((k) => q[k] != null && q.symbol !== "^VIX" && q.symbol.startsWith("^") && !["^TNX", "^IRX"].includes(q.symbol))
    .map((k) => `${q.value >= q[k] ? "Above" : "Below"} ${k.slice(3)}-day`);
  if (trend.length) sub.append(el("br"), trend.join(", "));
  return stat({ label: q.label, value: q.value == null ? "N/A" : q.unit === "%" ? `${num(q.value)}%` : num(q.value, priceDigits(q.value)),
    change: q.value == null ? undefined : q.change_1d, sub, href: ctx && q.symbol.startsWith("^") ? ctx.href("chart", q.symbol) : null });
};
const strip = (items) => { const box = el("div", "", { className: "stats" }); box.append(...items); return box; };

function regimeView(r, breadth) {
  const box = el("div", "", { className: "regime" });
  const head = el("p", "");
  head.append(el("b", r.label), r.checked === r.of ? ` ${r.passed} of ${r.of} rules hold.`
    : ` ${r.passed} of the ${r.checked} checked rules hold. ${r.checked} of ${r.of} checked; ${r.missing}.`);
  if (r.stale) head.append(" ", statusBadge("stale", "Uses old data"));
  const ul = el("ul", "", { className: "rules" });
  ul.append(...r.rules.map((x) => {
    const li = el("li");
    li.append(el("span", x.ok == null ? "N/A" : x.ok ? "Yes" : "No", { className: "badge" }), el("span", x.label), el("small", x.detail, { className: "muted" }));
    return li;
  }));
  const details = el("details");
  details.append(el("summary", "Rules and figures"), ul, muted(r.how));
  box.append(head, details);
  if (breadth.above_sma200 != null) box.append(muted(`Downloaded stocks above their 200-day average: ${breadth.above_sma200}%. Above 50-day: ${breadth.above_sma50}%. As of ${breadth.as_of}.`));
  return box;
}

function setupViews(setups, ctx) {
  return ["breakout", "pullback"].flatMap((kind) => {
    const rows = setups[kind], name = `${SETUP[kind]}s`;
    if (!rows.length) return [el("h3", `${name} (0)`), emptyState(`No ${SETUP[kind].toLowerCase()} setups at the last close.`)];
    const out = [el("h3", `${name} (${rows.length})`), dataTable({
      label: `${SETUP[kind]} setups`, rows: rows.slice(0, SHOWN), href: (r) => ctx.href("chart", r.symbol),
      columns: [
        { key: "symbol", label: "Ticker", cell: symbolCell, value: (r) => r.symbol },
        { key: "close", label: "Price", numeric: true, priority: 1, cell: (r) => price(r.close, r.currency), value: (r) => r.close },
        { key: "change_1d", label: "1 day", numeric: true, priority: 1, cell: (r) => change(r.change_1d, { digits: 1 }), value: (r) => r.change_1d },
        { key: "rsi", label: "RSI", numeric: true, cell: (r) => fmt(r.rsi, "n"), value: (r) => r.rsi },
        { key: "rel_volume", label: "Volume ÷ avg", numeric: true, cell: (r) => fmt(r.rel_volume, "x"), value: (r) => r.rel_volume }],
    })];
    if (rows.length > SHOWN) out.push(more(`${SHOWN} most traded of ${rows.length}. See all in the scanner`, ctx.href("screener")));
    return out;
  });
}

function overview(h, ctx) {
  const d = h.data, current = d.downloaded - d.stale;
  const status = el("p", `Checked ${current} of ${d.universe} stocks with current prices. `, { className: "muted small" });
  if (current && current < d.universe) status.append(toData(ctx));
  const watch = h.watchlist.length ? dataTable({
    label: "Watchlist", rows: h.watchlist, href: (r) => ctx.href("chart", r.symbol),
    columns: [
      { key: "symbol", label: "Ticker", cell: (r) => [el("b", r.symbol), el("small", r.as_of ? `${r.as_of} close` : "Not downloaded")] },
      { key: "close", label: "Price", numeric: true, priority: 1, value: (r) => r.close, cell: (r) => {
        const box = el("span", price(r.close, r.currency));
        if (r.status === "stale") box.append(el("br"), statusBadge("stale"));
        return box;
      } },
      { key: "change_1d", label: "1 day", numeric: true, priority: 1, value: (r) => r.change_1d, cell: (r) => change(r.change_1d, { digits: 1 }) },
      { key: "setups", label: "Setup", value: (r) => r.setups?.join(), cell: (r) => r.setups?.map((s) => SETUP[s]).join(", ") || "None" }],
  }) : emptyState("No tickers on your watchlist yet.", { action: more("Add tickers", ctx.href("watchlist")) });
  const trades = dataTable({
    label: "Recent trades", rows: h.trades, key: (t) => t.id, href: (t) => ctx.href("chart", t.symbol),
    empty: "No trades recorded yet. Record entries and exits below any chart.",
    columns: [
      { key: "symbol", label: "Ticker" }, { key: "date", label: "Date" },
      { key: "side", label: "Type", cell: (t) => t.side === "entry" ? "Entry" : "Exit" },
      { key: "price", label: "Price", numeric: true, priority: 1, cell: (t) => price(t.price) },
      { key: "shares", label: "Shares", numeric: true, cell: (t) => String(t.shares) }],
  });
  const setups = current ? setupViews(h.setups, ctx)
    : [emptyState("Setups appear once prices are downloaded and current.", { action: toData(ctx) })];
  const cols = el("div", "", { className: "home-cols" });
  const left = el("div"), right = el("div");
  left.append(section("Setups at the last close", {}, status, ...setups, muted("Candidates to research, not recommendations.")));
  const watchBox = section("Watchlist", {}, watch);
  if (h.watchlist_total > h.watchlist.length) watchBox.append(more(`See all ${h.watchlist_total}`, ctx.href("watchlist")));
  right.append(section("Market regime", {}, regimeView(h.regime, h.breadth)), watchBox, section("Recent trades", {}, trades));
  const sectors = el("div", "", { className: "cols" });
  for (const market of ["US", "TSX"]) {
    const rows = h.sectors.filter((s) => s.market === market);
    const part = el("div");
    part.append(el("h3", market), rows.length ? dataTable({
      label: `${market} sectors`, rows, key: (r) => r.sector,
      columns: [{ key: "sector", label: "Sector", cell: (r) => el("b", r.sector) },
        { key: "change_1d", label: "1 day", numeric: true, priority: 1, value: (r) => r.change_1d, cell: (r) => change(r.change_1d, { digits: 1 }) },
        { key: "change_20d", label: "20 days", numeric: true, priority: 1, value: (r) => r.change_20d, cell: (r) => change(r.change_20d, { digits: 1 }) }],
    }) : emptyState("No downloaded stocks.", { action: toData(ctx) }));
    sectors.append(part);
  }
  cols.append(left, right);
  return [strip(h.indexes.map((q) => quoteStat(q, ctx))), cols,
    section("Rates, oil and currency", {}, strip(h.macro.map((q) => quoteStat(q)))),
    section("Sector moves", { sub: "Median of downloaded stocks" }, sectors)];
}

/* ---------- morning brief ---------- */
function briefView(b, model, ctx) {
  const list = (items, none) => {
    if (!items.length) return muted(none);
    const ul = el("ul", "", { className: "brief-list" });
    ul.append(...items.map((i) => { const li = el("li"); li.append(...[i].flat()); return li; }));
    return ul;
  };
  const pct = (v) => v == null ? "N/A" : `${v > 0 ? "+" : ""}${num(v, 1)}%`;
  const moved = (rows) => rows.flatMap((r, i) => [i ? ", " : "", tickerLink(r.symbol), ` ${pct(r.change_1d)}`]);
  const part = (name, ...children) => { const box = el("div"); box.append(el("h3", name), ...children); return box; };
  const sectors = (market) => b.sectors.filter((s) => s.market === market)
    .map((s) => `${s.sector} ${pct(s.change_1d)} (20 days ${pct(s.change_20d)})`);

  const out = [muted(`Made ${when(b.made_at)} from data already downloaded. Latest close used: ${b.as_of ?? "none"}. ${b.markets.map(marketText).join(". ")}.`),
    part("Market regime", regimeView(b.regime, b.breadth)),
    part("Indexes, rates, oil and currency", strip([...b.indexes, ...b.macro].map((q) => quoteStat(q)))),
    part("Positions needing attention", list(b.positions.filter((p) => p.reasons.length)
      .map((p) => [tickerLink(p.symbol), ` ${p.reasons.join(" ")}`]),
      b.positions.length ? "None of your open positions raised a flag." : "You have no open positions.")),
    part("Results in the next 14 days (watchlist and holdings)", list(b.watchlist_earnings
      .map((e) => [tickerLink(e.symbol), ` ${e.date}${e.estimated ? " (estimated)" : ""}${e.held ? ", held" : ""}`]), "None known.")),
    part("Events in the next 7 days", list(b.events.map((e) => `${e.date} ${e.title}${e.estimated ? " (estimated)" : ""}`), "No known events.")),
    part("Setups", ...["breakout", "pullback"].map((k) => {
      const p = el("p", `${SETUP[k]}s: ${b.setups[k].count}. `, { className: "small" });
      p.append(...moved(b.setups[k].rows));
      return p;
    })),
    part("Biggest moves", ...[["Your tickers", b.movers.yours], ["All downloaded stocks", b.movers.market]].map(([name, m]) => {
      const p = el("p", `${name}. Up: `, { className: "small" });
      p.append(...(m.up.length ? moved(m.up) : ["none"]), ". Down: ", ...(m.down.length ? moved(m.down) : ["none"]), ".");
      return p;
    })),
    part("Sectors, median 1-day move", ...["US", "TSX"].map((m) => muted(`${m}: ${sectors(m).join("; ") || "no data"}`))),
    part("Headlines", b.news.length ? headlineList(b.news) : muted("No recent headlines downloaded.")),
    part("What is missing", list(b.gaps, "Nothing known to be missing."))];

  const ai = el("div", "", { className: "no-print" });
  if (model.available) {
    const result = el("div");
    const run = button(`Summarise with ${model.model}`, { onClick: async () => {
      run.disabled = true;
      result.replaceChildren(loading("The local model is writing", 3));
      try {
        const r = await ctx.api("/brief/summary", { method: "POST", timeout: 100000 });
        result.replaceChildren(el("h3", "Written by a local model, may be wrong"), el("p", r.text, { className: "model-text" }), muted(`Model ${r.model}, running on this computer. Check figures against the brief.`));
      } catch (e) { result.replaceChildren(errorState(e.message)); }
      run.disabled = false;
    } });
    ai.append(run, result);
  } else ai.append(muted(`A plain-words summary by a local model is off. ${model.reason} The brief is complete without it.`));
  return [...out, ai];
}

export function mount(root, params, ctx) {
  const $ = build(root, MARKUP);
  loadStyle("panels/news");
  const box = $("brief");
  const showBrief = button("Morning brief", { icon: "file", onClick: open });
  $("head").append(pageHeader("Home", { actions: showBrief }));
  // Paper cannot be opened, so the brief prints its folded rules.
  let folded = [];
  addEventListener("beforeprint", () => { folded = [...root.querySelectorAll("#brief details:not([open])")]; folded.forEach((d) => d.open = true); }, { signal: ctx.signal });
  addEventListener("afterprint", () => folded.forEach((d) => d.open = false), { signal: ctx.signal });
  $("home-search").onsubmit = (e) => { e.preventDefault(); ctx.navigate("chart", $("home-ticker").value.trim()); };

  async function open() {
    showBrief.disabled = true;
    box.replaceChildren(loading("Writing the brief", 6));
    const close = button("Close brief", { onClick: () => { box.replaceChildren(); delete root.dataset.brief; showBrief.disabled = false; showBrief.focus(); } });
    try {
      const [b, model] = await Promise.all([ctx.api("/brief"), ctx.api("/brief/model").catch(() => ({ available: false, reason: "" }))]);
      const tools = el("div", "", { className: "toolbar no-print" });
      tools.append(button("Print", { onClick: () => print() }), close);
      root.dataset.brief = "open";
      box.replaceChildren(section("Morning brief", {}, tools, ...briefView(b, model, ctx)));
    } catch (e) {
      if (ctx.signal.aborted) return;
      showBrief.disabled = false;
      box.replaceChildren(errorState(e.message, { onRetry: open }));
    }
  }

  async function load() {
    const target = $("overview");
    target.replaceChildren(loading("Loading the market overview", 6));
    try {
      const h = await ctx.api("/home");
      $("markets").textContent = h.markets.map(marketText).join(" · ");
      target.replaceChildren(...overview(h, ctx));
    } catch (e) {
      if (!ctx.signal.aborted) target.replaceChildren(errorState(e.message, { onRetry: load }));
    }
  }
  load();
}

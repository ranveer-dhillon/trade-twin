// One ticker on one page: the case for and against, levels, figures, news and dates.
import { build, el, link, loadStyle } from "../core/dom.js";
import { SETUP, num, price, priceDigits } from "../core/format.js";
import { button, change, dataTable, emptyState, errorState, loading, notice, pageHeader, section, sourceLine,
  statStrip, statusBadge, chip } from "../core/ui.js";
import { picker } from "../charts/picker.js";
import { fillPeers, fillTrend } from "../panels/fundamentals.js";
import { fill } from "../panels/news.js";

export const title = "Research";
export const nav = "Research";
export const group = "Research";
export const icon = "search";
export const styles = true;

const MARKUP = `
<div id="head"></div>
<div id="choose"></div>
<div id="body"></div>`;

const sentences = (items, none) => {
  if (!items.length) return el("p", none, { className: "muted small" });
  const ul = el("ul", "", { className: "points" });
  ul.append(...items.map((t) => el("li", t)));
  return ul;
};

export async function mount(root, { arg }, ctx) {
  const $ = build(root, MARKUP);
  await Promise.all([loadStyle("panels/fundamentals"), loadStyle("panels/news")]);
  if (ctx.signal.aborted) return;
  $("head").append(pageHeader("Research"));
  const form = picker(ctx, { onPick: (s) => ctx.navigate("research", s) });
  $("choose").append(form);
  if (!arg) return start($, ctx);
  form.input.value = arg.toUpperCase();
  await load($, ctx, arg.toUpperCase());
}

async function start($, ctx) {
  const box = el("div");
  $("body").append(section("Your watchlist tickers", {}, box));
  box.replaceChildren(loading("Loading tickers", 2));
  try {
    const lists = await ctx.api("/watchlists");
    const symbols = [...new Set(lists.flatMap((l) => l.items.map((i) => i.symbol)))];
    const chips = el("div", "", { className: "chips" });
    chips.append(...symbols.map((s) => chip(s, { onClick: () => ctx.navigate("research", s) })));
    box.replaceChildren(symbols.length ? chips : emptyState("Type a ticker above, or add tickers to a watchlist to list them here."));
  } catch (e) {
    if (!ctx.signal.aborted) box.replaceChildren(errorState(e.message, { onRetry: () => start($, ctx) }));
  }
}

async function load($, ctx, symbol) {
  const body = $("body");
  body.replaceChildren(loading(`Loading ${symbol}`, 6));
  let r;
  try { r = await ctx.api("/research/" + encodeURIComponent(symbol), { timeout: 90000 }); }
  catch (e) {
    if (!ctx.signal.aborted) body.replaceChildren(errorState(e.message, { title: `No research page for ${symbol}`, onRetry: () => load($, ctx, symbol) }));
    return;
  }
  const s = r.symbol, out = [];
  const head = el("div", "", { className: "quote-line" });
  const index = r.kind === "INDEX" || s.startsWith("^");  // points, not money, and nothing to buy
  head.append(el("h2", r.name ? `${s} · ${r.name}` : s), el("b", price(r.close, index ? null : r.currency)), change(r.change_1d, { digits: 1 }),
    statusBadge(r.status, r.status === "current" ? "Latest close" : r.status === "delayed" ? "Today's bar not finished" : "Stale"));
  out.push(head, sourceLine({ source: "Yahoo Finance (unofficial)", detail: `rules use the completed session of ${r.as_of}`, fetched_at: r.fetched_at }));
  if (r.warning) out.push(notice(r.warning));

  const actions = el("div", "", { className: "toolbar" });
  const go = (page, text, to) => ctx.pages.has(page) && actions.append(button(text, { href: to }));
  go("chart", "Chart", ctx.href("chart", s));
  if (!index) go("plans", "Plan a trade", ctx.href("plans", null, { new: s, entry: r.close }));
  go("alerts", "Set alert", ctx.href("alerts", null, { new: s, price: r.close }));
  go("replay", "Replay", ctx.href("replay", s));
  if (r.tradingview_url) {
    const tv = button("TradingView", { icon: "external", variant: "quiet", href: r.tradingview_url });
    tv.target = "_blank"; tv.rel = "noopener noreferrer";
    actions.append(tv);
  }
  out.push(actions);

  const e = r.earnings;
  out.push(statStrip([
    { label: "20 sessions", value: change(r.change_20d, { digits: 1 }) },
    { label: "Next results", value: e?.next ?? "N/A", sub: e?.next ? (e.estimated ? "Estimated" : "Announced") : "See why below" },
    { label: "Setups matched", value: r.setups.filter((x) => x.matched).map((x) => SETUP[x.setup]).join(", ") || "None" },
    ...(r.position ? [{ label: "You hold", value: r.position.reason ? "N/A" : `${r.position.shares} shares`,
      sub: r.position.reason ?? `average cost ${price(r.position.avg_cost, r.currency)}` }] : []),
  ]));
  if (e?.basis) out.push(el("p", e.next ? `Results date ${e.estimated ? "estimate" : ""}: ${e.basis}.` : `No results date. ${e.basis}`, { className: "muted small" }));
  if (r.benchmark_note) out.push(el("p", r.benchmark_note, { className: "muted small" }));

  const cols = el("div", "", { className: "cols" });
  cols.append(
    section("For", {}, sentences(r.bull, "No rule speaks for a long trade at the last close.")),
    section("Against", {}, sentences(r.bear, "No rule speaks against at the last close.")));
  out.push(cols, section("What would invalidate the case", {}, sentences(r.invalidation, "Not enough history to work out levels.")),
    el("p", "Fixed rules over computed figures, not advice. No language model is used.", { className: "muted small" }));

  const levels = dataTable({
    label: "Key levels", rows: [...r.levels, ...r.saved_levels.map((l) => ({ label: `Saved: ${l.label || l.kind}`, value: l.price }))],
    key: (l) => l.label + l.value, empty: "Not enough history for levels.",
    columns: [{ key: "label", label: "Level", cell: (l) => el("b", l.label), sortable: false },
      { key: "value", label: "Price", numeric: true, priority: 1, cell: (l) => num(l.value, priceDigits(l.value)) },
      { key: "distance_pct", label: "From last close", numeric: true, priority: 1, cell: (l) => l.distance_pct == null ? "" : `${num(Math.abs(l.distance_pct), 1)}% ${l.distance_pct >= 0 ? "above" : "below"}` }],
  });
  const rules = el("details");
  rules.append(el("summary", "Setup rules one by one"));
  for (const x of r.setups) {
    rules.append(el("h3", `${SETUP[x.setup]}: ${x.matched == null ? "not enough history" : x.matched ? "matched" : "not matched"}`));
    rules.append(dataTable({
      label: `${SETUP[x.setup]} rules`, rows: x.rules, key: (q) => q.id,
      columns: [{ key: "label", label: "Rule", cell: (q) => q.label, sortable: false },
        { key: "ok", label: "Result", priority: 1, sortable: false, cell: (q) => q.ok == null ? "N/A" : q.ok ? "Pass" : "Fail" },
        { key: "value", label: "Value", numeric: true, sortable: false, cell: (q) => num(q.value) },
        { key: "threshold", label: "Needs", numeric: true, sortable: false, cell: (q) => `${q.op} ${num(q.threshold)}` }],
    }));
  }
  out.push(section("Key levels", {}, levels, rules));

  const trend = el("div"), peers = el("div"), news = el("div"), filings = el("div");
  out.push(section("Five-year trend", {}, trend), section("Peers", {}, peers));
  const feeds = el("div", "", { className: "cols" });
  feeds.append(section("Headlines", {}, news), section("Filings", {}, filings));
  out.push(feeds);
  if (ctx.pages.has("calendar")) { const a = link("All upcoming events", ctx.href("calendar")); a.className = "more"; out.push(a); }
  body.replaceChildren(...out);
  const current = () => !ctx.signal.aborted;
  fillTrend(trend, ctx, s, current);
  fillPeers(peers, ctx, s, current);
  fill(news, ctx, "news", s, current);
  fill(filings, ctx, "filings", s, current);
}

// Results dates, dividends and central bank and economic events.
import { build, el, loadStyle, say, tickerLink } from "../core/dom.js";
import { when } from "../core/format.js";
import { button, dataTable, emptyState, errorState, loading, notice, pageHeader, section, segmented, select, field, toolbar } from "../core/ui.js";
import { outside } from "../panels/news.js";

export const title = "Calendar";
export const nav = "Calendar";
export const group = "Market";
export const icon = "calendar";
export const styles = true;

const KINDS = { earnings: "Results", dividend: "Ex-dividend", central_bank: "Central bank", economic: "Economic release" };
const RANGES = [["14", "Next 14 days"], ["90", "Next 90 days"], ["-30", "Last 30 days"]];
const MARKUP = `
<div id="head"></div>
<div id="controls"></div>
<div id="msg" role="status"></div>
<div id="body"></div>`;

// Exchange dates, worked out from today's date in New York.
const shift = (days) => {
  const d = new Date();
  d.setDate(d.getDate() + days);
  return d.toLocaleDateString("en-CA", { timeZone: "America/New_York" });
};

export function mount(root, params, ctx) {
  const $ = build(root, MARKUP);
  let range = "90", kind = "", run = 0;
  const lookUp = button("Look up results dates", { onClick: async () => {
    lookUp.disabled = true;
    say($("msg"), "Looking up your tickers");
    try {
      const r = await ctx.api("/calendar/refresh", { method: "POST", timeout: 120000 });
      say($("msg"), `${r.done || r.failed.length ? `Looked up ${r.done} ${r.done === 1 ? "ticker" : "tickers"}.` : "Every ticker was looked up in the last day."}${r.remaining ? ` ${r.remaining} still to do: press again.` : ""}${r.failed.length ? ` Failed: ${r.failed.map((f) => f.symbol).join(", ")}.` : ""}`, !!r.failed.length);
      await load();
    } catch (e) { say($("msg"), e.message, true); }
    lookUp.disabled = false;
  } });
  $("head").append(pageHeader("Calendar", { sub: "For your holdings, plans and watchlists", actions: lookUp }));
  const types = field("Type", select([{ value: "", label: "All types" }, ...Object.entries(KINDS).map(([value, label]) => ({ value, label }))], "", { onchange: (e) => { kind = e.target.value; load(); } }), { hideLabel: true });
  $("controls").append(toolbar(segmented(RANGES.map(([value, label]) => ({ value, label })), range, (v) => { range = v; load(); }, { label: "Date range" }), types));

  async function load() {
    const id = ++run, body = $("body");
    body.replaceChildren(loading("Loading events", 5));
    const days = +range;
    const query = new URLSearchParams({ from: shift(Math.min(0, days)), to: shift(Math.max(0, days)) });
    if (kind) query.set("kinds", kind);
    let c;
    try { c = await ctx.api("/calendar?" + query, { timeout: 60000 }); }
    catch (e) {
      if (id === run && !ctx.signal.aborted) body.replaceChildren(errorState(e.message, { onRetry: load }));
      return;
    }
    if (id !== run) return;
    const out = c.warnings.map((w) => notice(w));
    const events = days < 0 ? [...c.events].reverse() : c.events;
    out.push(events.length ? dataTable({
      label: "Events", rows: events, key: (e) => e.date + e.kind + e.title,
      columns: [
        { key: "date", label: "Date", cell: (e) => [el("b", e.date), ...(e.time_utc ? [el("small", when(e.time_utc))] : [])] },
        { key: "title", label: "Event", priority: 1, wide: true, value: (e) => e.title,
          cell: (e) => e.symbol ? [tickerLink(e.symbol), " " + e.title.slice(e.symbol.length).trim()] : e.url ? outside(e.title, e.url) : e.title },
        { key: "kind", label: "Type", cell: (e) => KINDS[e.kind], value: (e) => KINDS[e.kind] },
        { key: "estimated", label: "Date is", priority: 1, cell: (e) => e.estimated ? el("span", "Estimated", { className: "badge", title: e.basis ?? "" }) : "Announced" },
        { key: "source", label: "Source", cell: (e) => e.source },
      ],
    }) : emptyState("No events in this period for your tickers.", { title: "Nothing scheduled" }));
    if (!c.symbols.length) out.push(el("p", "Results and dividend dates appear once you have tickers on a watchlist, a plan or a position.", { className: "muted small" }));
    if (events.some((e) => e.estimated)) out.push(el("p", "Estimated dates are worked out from past release dates. Check the company's own announcement.", { className: "muted small" }));
    if (c.no_earnings_date.length) {
      const d = el("details"), ul = el("ul", "", { className: "plain" });
      ul.append(...c.no_earnings_date.map((n) => el("li", `${n.symbol}: ${n.reason}`)));
      d.append(el("summary", `No results date for ${c.no_earnings_date.length} ${c.no_earnings_date.length === 1 ? "ticker" : "tickers"}`), ul);
      out.push(d);
    }
    const missing = el("ul", "", { className: "plain" });
    missing.append(...c.unavailable.map((u) => {
      const li = el("li"), a = outside("Official schedule", u.url);
      a.className = "more";
      li.append(el("b", u.title), el("p", u.reason, { className: "muted small" }), a);
      return li;
    }));
    out.push(section("Not available here", {}, missing));
    body.replaceChildren(...out);
  }
  loadStyle("panels/news");
  load();
}

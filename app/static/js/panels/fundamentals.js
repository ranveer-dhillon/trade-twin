// Ratios, the multi-year trend and peer comparison for one ticker.
import { build, el, say } from "../core/dom.js";
import { compact, fmt, num, when } from "../core/format.js";
import { dataTable, emptyState, errorState, loading, notice } from "../core/ui.js";

export const slot = "below";
export const styles = true;

const PEER_COLS = [["market_cap", "Market cap", "money"], ["pe", "P/E", "x"], ["ps", "P/S", "x"], ["ev_ebitda", "EV/EBITDA", "x"], ["net_margin", "Net margin", "%"], ["roe", "ROE", "%"], ["roic", "ROIC", "%"], ["revenue_growth", "Rev. growth", "%"], ["debt_equity", "Debt/eq.", "x"], ["change_20d", "20-day chg", "%"]];
// key, label, unit, drawn as a chart
const TREND = [["revenue", "Revenue", "money", true], ["net_income", "Net income", "money", true], ["eps", "Diluted EPS", "n2", true],
  ["gross_margin", "Gross margin", "%"], ["operating_margin", "Operating margin", "%"], ["net_margin", "Net margin", "%", true],
  ["roe", "Return on equity", "%", true], ["fcf", "Free cash flow", "money", true], ["debt", "Debt", "money", true]];
const show = (v, unit) => unit === "n2" ? num(v) : fmt(v, unit);

// Bars share a zero line, so losses hang below it. Lengths are only for drawing; the figures are printed.
function bars(years, key, label, unit) {
  const values = years.map((y) => y[key]).filter((v) => v != null);
  if (!values.length) return null;
  const top = Math.max(0, ...values), bottom = Math.min(0, ...values), span = top - bottom || 1;
  const box = el("figure", "", { className: "trend" });
  const list = el("ol");
  list.style.setProperty("--zero", `${100 * top / span}%`);
  list.append(...years.map((y) => {
    const v = y[key], li = el("li"), plot = el("i");
    if (v != null) {
      const bar = el("b");
      bar.style.height = `${100 * Math.abs(v) / span}%`;
      bar.style.top = `${100 * (v >= 0 ? top - v : top) / span}%`;
      plot.append(bar);
    }
    li.append(el("span", show(v, unit)), plot, el("small", y.end.slice(0, 4)));
    return li;
  }));
  box.append(el("figcaption", label), list);
  return box;
}

export function trendView(d) {
  const out = [];
  if (d.stale) out.push(notice("Showing older figures: the last refresh failed."));
  if (!d.years.length) out.push(emptyState(d.note ?? "No annual figures are available."));
  else {
    const grid = el("div", "", { className: "trends" });
    grid.append(...TREND.filter((t) => t[3]).map(([k, label, unit]) => bars(d.years, k, label, unit)).filter(Boolean));
    out.push(el("p", `${d.years.length} fiscal ${d.years.length === 1 ? "year" : "years"}, amounts in ${d.currency}. Year is the year the fiscal period ends.`, { className: "muted small" }), grid);
    out.push(dataTable({
      label: "Annual figures", rows: [...d.years].reverse(), key: (y) => y.end,
      columns: [{ key: "end", label: "Year to", cell: (y) => el("b", y.end), sortable: false },
        { key: "source", label: "Source", priority: 1, sortable: false },
        ...TREND.map(([k, label, unit]) => ({ key: k, label, numeric: true, sortable: false, cell: (y) => show(y[k], unit) }))],
    }));
    if (d.note) out.push(el("p", d.note, { className: "muted small" }));
    const c = d.cross_check;
    if (c.compared) out.push(el("p", c.differences.length
      ? `Checked against Yahoo: ${c.differences.length} of ${c.compared} figures differ by more than 2%. ${c.differences.slice(0, 4).map((x) => `${x.field.replace("_", " ")} ${x.end}: SEC ${compact(x.sec)}, Yahoo ${compact(x.yahoo)}`).join("; ")}.`
      : `Checked against Yahoo: ${c.compared} figures agree within 2%.`, { className: "muted small" }));
  }
  if (d.fetched_at) out.push(el("p", `Source: ${d.source}, fetched ${when(d.fetched_at)}`, { className: "source" }));
  return out;
}

export async function fillTrend(box, ctx, symbol, current = () => true) {
  box.replaceChildren(loading("Loading annual figures", 4));
  try {
    const d = await ctx.api(`/fundamentals/${encodeURIComponent(symbol)}/annual`, { timeout: 90000 });
    if (current()) box.replaceChildren(...trendView(d));
  } catch (e) {
    if (current() && e.message) box.replaceChildren(errorState(e.message, { onRetry: () => fillTrend(box, ctx, symbol, current) }));
  }
}

export async function fillPeers(box, ctx, symbol, current = () => true) {
  box.replaceChildren(el("p", "Loading peers. The first time, each company is fetched in turn, which can take half a minute. The rest of the page works meanwhile.", { className: "muted small" }), loading("Loading peers", 4));
  let p;
  try { p = await ctx.api("/peers/" + encodeURIComponent(symbol), { timeout: 90000 }); }
  catch (e) {
    if (current() && e.message) box.replaceChildren(errorState(e.message, { onRetry: () => fillPeers(box, ctx, symbol, current) }));
    return;
  }
  if (!current()) return;
  if (p.reason) return box.replaceChildren(el("p", p.reason, { className: "muted" }));
  const own = p.rows[0]?.symbol;
  const median = { symbol: "Median", ...p.median };
  const table = dataTable({
    label: "Peers", rows: [...p.rows, median], key: (r) => r.symbol, rowClass: (r) => r.symbol === own ? "me" : "",
    href: (r) => r.symbol === "Median" ? null : ctx.href("chart", r.symbol),
    columns: [{ key: "symbol", label: "Ticker", cell: (r) => el("b", r.symbol), sortable: false },
      ...PEER_COLS.map(([k, label, u], i) => ({ key: k, label, numeric: true, priority: i < 2 ? 1 : 2, value: (r) => r[k],
        cell: (r) => k === "market_cap" && r[k] != null ? `${fmt(r[k], u)} ${r.currency ?? p.rows[0].currency}` : fmt(r[k], u) })),
      { key: "statement_period", label: "Statements to", priority: 3, sortable: false,
        cell: (r) => r.symbol === "Median" ? "" : `${r.statement_period ?? "None"}${r.statement_old ? " (old)" : ""}` }],
  });
  const places = PEER_COLS.filter(([k]) => p.ranks[k]).map(([k, label]) => `${label} ${p.ranks[k].rank} of ${p.ranks[k].of}`);
  box.replaceChildren(
    el("p", `Group: ${p.basis}. Median of ${p.median_of} downloaded companies${p.similar_size ? " of similar size" : ""}.${p.failed.length ? ` Could not load: ${p.failed.join(", ")}.` : ""}`, { className: "muted small" }),
    table,
    ...(places.length ? [el("p", `${own} by rank, 1 is the highest figure: ${places.join(", ")}.`, { className: "small" })] : []));
}

const MARKUP = `
<div class="section-head"><h2 id="fund-h">Fundamentals</h2></div>
<div id="fund-msg" role="status"></div>
<div id="fund-body"></div>
<h3>Five-year trend</h3>
<div id="fund-trend"></div>
<button id="peers-btn" type="button" hidden>Compare with peers</button>
<div id="peers"></div>`;

export function create(box, { ctx }) {
  const $ = build(box, MARKUP);
  box.setAttribute("aria-labelledby", "fund-h");
  let symbol = null, run = 0;

  async function load(id) {
    $("fund-body").replaceChildren(loading("Loading fundamentals", 4)); $("peers").replaceChildren(); $("peers-btn").hidden = true;
    say($("fund-msg"), "");
    fillTrend($("fund-trend"), ctx, symbol, () => id === run);
    let f;
    try { f = await ctx.api("/fundamentals/" + encodeURIComponent(symbol)); }
    catch (e) { if (id === run && e.message) $("fund-body").replaceChildren(errorState(e.message, { onRetry: () => load(++run) })); return; }
    if (id !== run) return;
    const st = f.statements, est = f.estimates;
    say($("fund-msg"), [st.warning, est.warning].filter(Boolean).join(" "), true);
    const groups = Map.groupBy(f.metrics, (m) => m.group), out = [];
    const about = [f.sector, f.industry].filter(Boolean).join(" · ") || "Sector unknown";
    out.push(el("p", `${about}. ${st.period ? `Latest reported period ends ${st.period}, fetched ${when(st.fetched_at)}${st.stale ? " (stale)" : ""}. Figures in ${f.statement_currency ?? "the reporting currency"} · Source: Yahoo Finance (unofficial); ratios calculated here.` : "No financial statements for this ticker."}`, { className: "muted small" }));
    if (st.old) out.push(notice(`These statements are old: the latest period ends ${st.period}.`));
    if (f.inactive) out.push(notice("This ticker has no recent trading, so ratios that use the price are not shown."));
    if (!est.available && st.period) out.push(el("p", `Forward P/E, PEG, estimate revisions and short interest are unavailable. ${est.error}`, { className: "muted small" }));
    const grid = el("div", "", { className: "metrics" });
    for (const [name, items] of groups) {
      const section = el("section"); section.append(el("h3", name));
      const dl = el("dl");
      for (const m of items) {
        const dd = el("dd", m.key === "market_cap" && m.value != null ? `${fmt(m.value, m.unit)} ${f.currency}` : fmt(m.value, m.unit));
        const detail = m.reason === est.error ? "" : m.reason ?? [m.note, m.as_of && `as of ${m.as_of}`].filter(Boolean).join(" · ");
        if (detail) dd.append(el("small", detail));
        dl.append(el("dt", m.label), dd);
      }
      section.append(dl); grid.append(section);
    }
    out.push(grid);
    const r = f.revisions_30d;
    if (r?.up != null && r?.down != null) out.push(el("p", `Analyst changes to this year's EPS estimate in the last 30 days: ${r.up} up, ${r.down} down.`, { className: "small" }));
    $("fund-body").replaceChildren(...out);
    $("peers-btn").hidden = !st.period;
  }

  $("peers-btn").onclick = async () => {
    const id = run;
    $("peers-btn").disabled = true;
    await fillPeers($("peers"), ctx, symbol, () => id === run);
    $("peers-btn").disabled = false;
  };

  return { update({ meta }) { symbol = meta.symbol; load(++run); } };
}

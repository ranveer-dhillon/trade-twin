// Ratios and peer comparison for the charted ticker.
import { build, el, say } from "../core/dom.js";
import { fmt, when } from "../core/format.js";
import { dataTable, errorState, loading } from "../core/ui.js";

export const slot = "below";
export const styles = true;

const PEER_COLS = [["market_cap", "Market cap", "money"], ["pe", "P/E", "x"], ["ps", "P/S", "x"], ["ev_ebitda", "EV/EBITDA", "x"], ["net_margin", "Net margin", "%"], ["roe", "ROE", "%"], ["roic", "ROIC", "%"], ["revenue_growth", "Rev. growth", "%"], ["debt_equity", "Debt/eq.", "x"], ["change_20d", "20-day chg", "%"]];
const MARKUP = `
<div class="section-head"><h2 id="fund-h">Fundamentals</h2></div>
<div id="fund-msg" role="status"></div>
<div id="fund-body"></div>
<button id="peers-btn" type="button" hidden>Compare with peers</button>
<div id="peers"></div>`;

export function create(box, { ctx }) {
  const $ = build(box, MARKUP);
  box.setAttribute("aria-labelledby", "fund-h");
  let symbol = null, run = 0;

  async function load(id) {
    $("fund-body").replaceChildren(loading("Loading fundamentals", 4)); $("peers").replaceChildren(); $("peers-btn").hidden = true;
    say($("fund-msg"), "");
    let f;
    try { f = await ctx.api("/fundamentals/" + encodeURIComponent(symbol)); }
    catch (e) { if (id === run && e.message) $("fund-body").replaceChildren(errorState(e.message, { onRetry: () => load(++run) })); return; }
    if (id !== run) return;
    const st = f.statements, est = f.estimates;
    say($("fund-msg"), [st.warning, est.warning].filter(Boolean).join(" "), true);
    const groups = Map.groupBy(f.metrics, (m) => m.group), out = [];
    const about = [f.sector, f.industry].filter(Boolean).join(" · ") || "Sector unknown";
    out.push(el("p", `${about}. ${st.period ? `Statements to ${st.period}, fetched ${when(st.fetched_at)}${st.stale ? " (stale)" : ""} · Source: Yahoo Finance (unofficial); ratios calculated here.` : "No financial statements for this ticker."}`, { className: "muted small" }));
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
    $("peers").replaceChildren(el("p", "Loading peers. This can take about 10 seconds the first time.", { className: "muted small" }), loading("Loading peers", 4));
    try {
      const p = await ctx.api("/peers/" + encodeURIComponent(symbol), { timeout: 90000 });
      if (id !== run) return;
      if (p.reason) return $("peers").replaceChildren(el("p", p.reason, { className: "muted" }));
      const own = p.rows[0]?.symbol;
      const t = dataTable({
        label: "Peers", rows: p.rows, href: (r) => `#chart/${encodeURIComponent(r.symbol)}`, rowClass: (r) => r.symbol === own ? "me" : "",
        columns: [{ key: "symbol", label: "Ticker", cell: (r) => el("b", r.symbol) },
          ...PEER_COLS.map(([k, label, u], i) => ({ key: k, label, numeric: true, priority: i < 2 ? 1 : 2, value: (r) => r[k],
            cell: (r) => k === "market_cap" && r[k] != null ? `${fmt(r[k], u)} ${r.currency}` : fmt(r[k], u) }))],
      });
      $("peers").replaceChildren(el("p", `Same list, same group: ${p.basis}. Closest by market cap where known.${p.failed.length ? ` Could not load: ${p.failed.join(", ")}.` : ""}`, { className: "muted small" }), t);
    } catch (e) { if (id === run) $("peers").replaceChildren(errorState(e.message, { onRetry: () => $("peers-btn").click() })); }
    finally { $("peers-btn").disabled = false; }
  };

  return { update({ meta }) { symbol = meta.symbol; load(++run); } };
}

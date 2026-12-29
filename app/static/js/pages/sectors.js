import { el } from "../core/dom.js";
import { num } from "../core/format.js";
import { button, change, dataTable, emptyState, errorState, heatmap, loading, notice, pageHeader, segmented } from "../core/ui.js";

export const title = "Sectors";
export const nav = "Sectors";
export const group = "Market";
export const icon = "sectors";
export const styles = true;

const HORIZONS = [["1", "1 day", 2], ["5", "5 sessions", 5], ["20", "20 sessions", 10], ["63", "63 sessions", 15]];
let market = "US", horizon = "1", sort = null;

export async function mount(root, { query }, ctx) {
  if (query.market === "US" || query.market === "TSX") market = query.market;
  const body = el("div");
  let data = null, run = 0;
  const tools = el("div", "", { className: "toolbar" });
  const windows = segmented(HORIZONS.map(([value, label]) => ({ value, label })), horizon, (v) => { horizon = v; if (data) draw(); }, { label: "Period shown in the map" });
  windows.classList.add("horizon");
  tools.append(segmented([{ value: "US", label: "US" }, { value: "TSX", label: "TSX" }], market, (v) => { market = v; load(); }, { label: "Market" }), windows);
  root.append(pageHeader("Sectors"), tools, body);

  const to = (s) => ctx.href("screener", null, { sector: s.sector, market });

  function draw() {
    const [, label, max] = HORIZONS.find(([v]) => v === horizon);
    const key = `change_${horizon}d`;
    const have = data.sectors.reduce((n, s) => n + s.data, 0), total = data.sectors.reduce((n, s) => n + s.count, 0);
    const out = [el("p", `Equal-weighted average of each sector's stocks, to the close of ${data.as_of ?? "N/A"}. ${have} of ${total} stocks have that close. Select a sector to scan it.`, { className: "muted small" })];
    if (!have) return body.replaceChildren(emptyState(`No ${market} prices are downloaded yet. Use Download all lists on the Data page.`,
      { action: button("Go to the Data page", { href: ctx.href("data") }) }));
    if (data.as_of < data.expected_session) {
      const behind = notice(`The latest completed session is ${data.expected_session}. To update, `, { tone: "warn" });
      behind.lastChild.append(el("a", "download all lists on the Data page", { href: ctx.href("data") }), ".");
      out.push(behind);
    }
    const map = heatmap(data.sectors.map((s) => ({ label: s.sector, value: s[key], href: to(s),
      sub: `${label}. ${s.data} of ${s.count}, ${s.pct_above_sma50 == null ? "N/A" : num(s.pct_above_sma50, 0) + "%"} above 50-day` })), { max });
    map.classList.add("sector-map");
    out.push(map, dataTable({
      label: "Sector moves", rows: data.sectors, key: (s) => s.sector, href: to, sort, onSort: (s) => sort = s,
      columns: [
        { key: "sector", label: "Sector", value: (s) => s.sector },
        ...HORIZONS.map(([h, name]) => ({ key: `change_${h}d`, label: name, numeric: true, priority: h === "1" ? 1 : 2,
          cell: (s) => change(s[`change_${h}d`]), value: (s) => s[`change_${h}d`] })),
        { key: "above", label: "Above 50-day", numeric: true, cell: (s) => s.pct_above_sma50 == null ? "N/A" : num(s.pct_above_sma50, 0) + "%", value: (s) => s.pct_above_sma50 },
        { key: "data", label: "With data", numeric: true, cell: (s) => `${s.data} of ${s.count}`, value: (s) => s.data },
      ],
    }));
    body.replaceChildren(...out);
  }

  async function load() {
    const id = ++run;
    history.replaceState(null, "", ctx.href("sectors", null, { market }));
    body.replaceChildren(loading("Averaging sectors", 8));
    try {
      const r = await ctx.api("/sectors?market=" + market, { timeout: 90000 });
      if (id !== run) return;
      data = r;
      draw();
    } catch (e) {
      if (id === run && e.message) body.replaceChildren(errorState(e.message, { onRetry: load }));
    }
  }
  await load();
}

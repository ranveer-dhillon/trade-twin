import { $, api, compact, css, el, fmt, num, priceDigits, say, send, table, tickerLink, when } from "./util.js";
import { loadScreener, loadWatchlist, isWatched, toggleWatch } from "./lists.js";
import { loadHome } from "./home.js";
const LC = window.LightweightCharts;

// ---- chart ----
const RANGES = { "3M": 63, "6M": 126, "1Y": 252, "2Y": 504, "All": Infinity };
const LINES = [["sma20", "SMA 20", "--s1"], ["sma50", "SMA 50", "--s2"], ["sma200", "SMA 200", "--s3"]];
let current = null, chart = null, range = "6M", loadId = 0;

function drawLegend(bar) {
  const d = priceDigits(bar.close), box = $("legend");
  const item = (label, value, color) => {
    const s = el("span"); if (color) { const i = el("i"); i.style.background = css(color); s.append(i); }
    s.append(`${label} ${value}`); return s;
  };
  box.replaceChildren(item(bar.time, ""), item("O", num(bar.open, d)), item("H", num(bar.high, d)), item("L", num(bar.low, d)), item("C", num(bar.close, d)),
    ...LINES.map(([k, l, c]) => item(l, num(bar[k], d), c)),
    item("Volume", compact(bar.volume)), item("20-day avg", compact(bar.vol_avg20), "--s7"),
    item("RSI 14", num(bar.rsi14, 1)), item("ATR 14", num(bar.atr14, d)));
}

function applyRange() {
  const n = current.bars.length, count = Math.min(RANGES[range], n);
  chart.timeScale().setVisibleLogicalRange({ from: n - count - 0.5, to: n + 2 });
  [...$("ranges").children].forEach((b) => b.setAttribute("aria-pressed", b.textContent === range));
}

function drawChart() {
  chart?.remove();
  const { bars, executions } = current, d = priceDigits(bars.at(-1).close);
  chart = LC.createChart($("chart"), {
    autoSize: true,
    layout: { background: { color: css("--surface") }, textColor: css("--muted"), attributionLogo: true,
      panes: { separatorColor: css("--line"), enableResize: true } },
    grid: { vertLines: { visible: false }, horzLines: { color: css("--line") } },
    rightPriceScale: { borderVisible: false }, timeScale: { borderVisible: false },
    crosshair: { mode: LC.CrosshairMode.Normal },
  });
  const quiet = { priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false };
  const points = (key) => bars.map((b) => b[key] == null ? { time: b.time } : { time: b.time, value: b[key] });
  const line = (key, color, pane, extra = {}) => {
    const s = chart.addSeries(LC.LineSeries, { color: css(color), lineWidth: 2, ...quiet, ...extra }, pane);
    s.setData(points(key)); return s;
  };
  const up = css("--up"), down = css("--down");
  const candles = chart.addSeries(LC.CandlestickSeries, {
    upColor: "rgba(0,0,0,0)", borderUpColor: up, wickUpColor: up,
    downColor: down, borderDownColor: down, wickDownColor: down,
    priceFormat: { type: "price", precision: d, minMove: 10 ** -d },
  });
  candles.setData(bars);
  LINES.forEach(([key, , color]) => line(key, color, 0));

  chart.addSeries(LC.HistogramSeries, { color: css("--vol"), priceFormat: { type: "volume" }, ...quiet }, 1).setData(points("volume"));
  line("vol_avg20", "--s7", 1, { priceFormat: { type: "volume" } });
  const rsi = line("rsi14", "--s1", 2, { lastValueVisible: true,
    autoscaleInfoProvider: () => ({ priceRange: { minValue: 10, maxValue: 90 } }) });
  [70, 30].forEach((price) => rsi.createPriceLine({ price, color: css("--muted"), lineWidth: 1, lineStyle: LC.LineStyle.Dashed, axisLabelVisible: false }));
  line("atr14", "--s1", 3, { lastValueVisible: true, priceFormat: { type: "price", precision: d, minMove: 10 ** -d } });
  chart.panes().forEach((p, i) => p.setStretchFactor([6, 1.3, 1.5, 1.2][i]));

  ["", "Volume, 20-day avg", "RSI 14", "ATR 14"].forEach((text, i) => text && LC.createTextWatermark(chart.panes()[i],
    { horzAlign: "left", vertAlign: "top", lines: [{ text, color: css("--muted"), fontSize: 12 }] }));

  // Pin a weekend or holiday date to the next bar so it is still visible.
  const markers = executions.flatMap((e) => {
    const bar = bars.find((b) => b.time >= e.date);
    if (!bar || e.date < bars[0].time) return [];
    const entry = e.side === "entry";
    return [{ time: bar.time, position: entry ? "belowBar" : "aboveBar",
      shape: entry ? "arrowUp" : "arrowDown", color: css("--text"), text: `${entry ? "Entry" : "Exit"} ${num(e.price, priceDigits(e.price))}` }];
  }).sort((a, b) => a.time < b.time ? -1 : a.time > b.time ? 1 : 0);
  LC.createSeriesMarkers(candles, markers);

  const byTime = new Map(bars.map((b) => [b.time, b]));
  chart.subscribeCrosshairMove((p) => drawLegend(byTime.get(p.time) ?? bars.at(-1)));
  drawLegend(bars.at(-1));
  applyRange();
}

function drawExecutions() {
  const outside = current.executions.filter((e) => e.date < current.bars[0].time || e.date > current.bars.at(-1).time).length;
  const rows = current.executions.map((e) => {
    const b = el("button", "Delete", { type: "button" });
    b.setAttribute("aria-label", `Delete ${e.side} on ${e.date}`);
    b.onclick = async () => {
      if (!confirm(`Delete this ${e.side} from ${e.date}?`)) return;
      try { await api(`/executions/${e.id}`, { method: "DELETE" }); await load(current.meta.symbol); }
      catch (err) { say("exec-msg", err.message, true); }
    };
    return [e.date, e.side === "entry" ? "Entry" : "Exit", num(e.price, priceDigits(e.price)), String(e.shares), b];
  });
  $("exec-list").replaceChildren(rows.length ? table(["Date", "Type", "Price", "Shares", ""], rows) : el("p", "None recorded for this ticker.", { className: "muted" }));
  if (outside) $("exec-list").append(el("p", `${outside} outside the loaded price history, so not drawn on the chart.`, { className: "muted small" }));
}

async function load(symbol) {
  const id = ++loadId;
  say("chart-msg", `Loading ${symbol}…`);
  let data;
  try { data = await api("/chart/" + encodeURIComponent(symbol)); }
  catch (e) {
    if (id !== loadId) return;
    current = null; $("chart-body").hidden = true;  // never leave another ticker's chart under an error
    return say("chart-msg", e.message, true);
  }
  if (id !== loadId) return;
  current = data;
  const m = data.meta, last = data.bars.at(-1);
  $("ticker").value = m.symbol;
  localStorage.setItem("symbol", m.symbol);
  if (!$("page-chart").hidden) history.replaceState(null, "", "#chart/" + encodeURIComponent(m.symbol));  // may have moved on while loading
  say("chart-msg", m.warning ?? "", !!m.warning);
  $("chart-body").hidden = false;
  $("chart-title").textContent = m.name ? `${m.symbol} · ${m.name}` : m.symbol;
  $("last-price").textContent = `${num(last.close, priceDigits(last.close))} ${m.currency ?? ""}`;
  $("badge").textContent = { current: "✓ Latest close", delayed: "◷ Session in progress, may be delayed 15+ min", stale: `⚠ Stale: missing ${m.expected_session} close` }[m.status];
  $("badge").dataset.status = m.status;
  $("tv").hidden = !m.tradingview_url; if (m.tradingview_url) $("tv").href = m.tradingview_url;
  $("provenance").textContent = `Source: Yahoo Finance via ${m.provider} (unofficial) · last bar ${m.last_bar} · fetched ${when(m.fetched_at)}`;
  drawChart(); drawExecutions(); drawWatch(); loadFundamentals(m.symbol, id);
  $("table").replaceChildren(table(["Date", "Open", "High", "Low", "Close", "SMA 20", "SMA 50", "SMA 200", "Volume", "RSI", "ATR"],
    data.bars.slice(-30).reverse().map((b) => { const d = priceDigits(b.close); return [b.time, num(b.open, d), num(b.high, d), num(b.low, d), num(b.close, d), num(b.sma20, d), num(b.sma50, d), num(b.sma200, d), compact(b.volume), num(b.rsi14, 1), num(b.atr14, d)]; }), true));
}

// ---- watch button, fundamentals, peers ----
async function drawWatch() {
  const symbol = current.meta.symbol, on = await isWatched(symbol).catch(() => false);
  if (current?.meta.symbol !== symbol) return;
  $("watch").textContent = on ? "★ On watchlist" : "☆ Add to watchlist";
  $("watch").setAttribute("aria-pressed", on);
}
$("watch").onclick = async () => {
  try { await toggleWatch(current.meta.symbol); await drawWatch(); } catch (e) { say("chart-msg", e.message, true); }
};

async function loadFundamentals(symbol, id) {
  $("fund-body").replaceChildren(); $("peers").replaceChildren(); $("peers-btn").hidden = true;
  say("fund-msg", "Loading fundamentals…");
  let f;
  try { f = await api("/fundamentals/" + encodeURIComponent(symbol)); }
  catch (e) { if (id === loadId) say("fund-msg", e.message, true); return; }
  if (id !== loadId) return;
  const st = f.statements, est = f.estimates;
  say("fund-msg", [st.warning, est.warning].filter(Boolean).join(" "), true);
  const groups = Map.groupBy(f.metrics, (m) => m.group), out = [];
  const about = [f.sector, f.industry].filter(Boolean).join(" · ") || "Sector unknown";
  out.push(el("p", `${about}. ${st.period ? `Statements to ${st.period}, fetched ${when(st.fetched_at)}${st.stale ? " (⚠ stale)" : ""} · Source: Yahoo Finance (unofficial); ratios calculated here.` : "No financial statements for this ticker."}`, { className: "muted small" }));
  if (!est.available && st.period) out.push(el("p", `Forward P/E, PEG, estimate revisions and short interest are unavailable. ${est.error}`, { className: "muted small" }));
  const grid = el("div", "", { className: "metrics" });
  for (const [name, items] of groups) {
    const box = el("section"); box.append(el("h3", name));
    const dl = el("dl");
    for (const m of items) {
      const dd = el("dd", m.key === "market_cap" && m.value != null ? `${fmt(m.value, m.unit)} ${f.currency}` : fmt(m.value, m.unit));
      const detail = m.reason === est.error ? "" : m.reason ?? [m.note, m.as_of && `as of ${m.as_of}`].filter(Boolean).join(" · ");
      if (detail) dd.append(el("small", detail));
      dl.append(el("dt", m.label), dd);
    }
    box.append(dl); grid.append(box);
  }
  out.push(grid);
  const r = f.revisions_30d;
  if (r?.up != null && r?.down != null) out.push(el("p", `Analyst changes to this year's EPS estimate in the last 30 days: ${r.up} up, ${r.down} down.`, { className: "small" }));
  $("fund-body").replaceChildren(...out);
  $("peers-btn").hidden = !st.period;
}
const PEER_COLS = [["market_cap", "Market cap", "money"], ["pe", "P/E", "x"], ["ps", "P/S", "x"], ["ev_ebitda", "EV/EBITDA", "x"], ["net_margin", "Net margin", "%"], ["roe", "ROE", "%"], ["roic", "ROIC", "%"], ["revenue_growth", "Rev. growth", "%"], ["debt_equity", "Debt/eq.", "x"], ["change_20d", "20-day chg", "%"]];
$("peers-btn").onclick = async () => {
  const symbol = current.meta.symbol, id = loadId;
  $("peers-btn").disabled = true;
  $("peers").replaceChildren(el("p", "Loading peers. This can take about 10 seconds the first time…", { className: "muted", role: "status" }));
  try {
    const p = await api("/peers/" + encodeURIComponent(symbol));
    if (id !== loadId) return;
    if (p.reason) return $("peers").replaceChildren(el("p", p.reason, { className: "muted" }));
    const t = table(["Ticker", ...PEER_COLS.map((c) => c[1])], p.rows.map((r) => [tickerLink(r.symbol), ...PEER_COLS.map(([k, , u]) => k === "market_cap" && r[k] != null ? `${fmt(r[k], u)} ${r.currency}` : fmt(r[k], u))]), true);
    t.tBodies[0].rows[0]?.classList.add("me");
    const wrap = el("div", "", { className: "scroll" }); wrap.append(t);
    $("peers").replaceChildren(el("p", `Same list, same group: ${p.basis}. Closest by market cap where known.${p.failed.length ? ` Could not load: ${p.failed.join(", ")}.` : ""}`, { className: "muted small" }), wrap);
  } catch (e) { if (id === loadId) $("peers").replaceChildren(el("p", e.message, { className: "error" })); }
  finally { $("peers-btn").disabled = false; }
};

Object.keys(RANGES).forEach((r) => { const b = el("button", r, { type: "button" }); b.onclick = () => { range = r; if (current) applyRange(); }; b.setAttribute("aria-pressed", r === range); $("ranges").append(b); });
$("ticker-form").onsubmit = (e) => { e.preventDefault(); load($("ticker").value); };
let timer;
$("ticker").oninput = (e) => {
  if (e.inputType === undefined || e.inputType === "insertReplacementText") return;  // picked from the list
  clearTimeout(timer);
  const q = $("ticker").value.trim();
  if (q.length < 2) return;
  timer = setTimeout(async () => {
    try { $("matches").replaceChildren(...(await api("/search?q=" + encodeURIComponent(q))).results.map((r) => el("option", r.name, { value: r.symbol }))); }
    catch { $("matches").replaceChildren(); }  // typing a ticker still works; Data sources shows the error
  }, 250);
};
$("exec-form").onsubmit = async (e) => {
  e.preventDefault();
  const f = Object.fromEntries(new FormData(e.target));
  try {
    await api("/executions", send("POST", { symbol: current.meta.symbol, side: f.side, date: f.date, price: +f.price, shares: +f.shares }));
    e.target.reset(); say("exec-msg", "Added."); await load(current.meta.symbol);
  } catch (err) { say("exec-msg", err.message, true); }
};
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => current && drawChart());

// ---- settings ----
const form = $("settings-form"), LISTS = ["markets", "setups"];
async function loadSettings() {
  form.inert = true;  // edits made before the saved values arrive would be overwritten
  try {
    const s = await api("/settings");
    for (const [k, v] of Object.entries(s)) {
      if (LISTS.includes(k)) form.querySelectorAll(`[name=${k}]`).forEach((c) => c.checked = v.includes(c.value));
      else if (typeof v === "boolean") form.elements[k].checked = v;
      else form.elements[k].value = v ?? "";
    }
    form.inert = false;
  } catch (e) { say("settings-msg", e.message, true); }
}
form.onsubmit = async (e) => {
  e.preventDefault();
  const f = new FormData(form), out = { account_currency: f.get("account_currency"), price_provider: f.get("price_provider"), use_fallback_provider: f.has("use_fallback_provider") };
  LISTS.forEach((k) => out[k] = f.getAll(k));
  ["account_size", "risk_per_trade_pct", "breakout_volume_multiple", "history_years"].forEach((k) => out[k] = f.get(k) === "" ? null : +f.get(k));
  try { await api("/settings", send("PUT", out)); say("settings-msg", "Saved."); }
  catch (err) { say("settings-msg", err.message, true); }
};

// ---- sources ----
async function loadSources() {
  try {
    const s = await api("/sources");
    $("sources").replaceChildren(table(["Source", "Used for", "Last success", "Last error", "Notes"],
      s.sources.map((x) => [x.id, x.use, when(x.last_ok), x.last_error ? `${when(x.last_error_at)}: ${x.last_error}` : "none", x.note])));
    $("planned").replaceChildren(...s.planned.map((p) => el("li", `${p.feature}: ${p.when}`)));
  } catch (e) { $("sources").replaceChildren(el("p", e.message, { className: "error" })); }
}
async function loadFx() {
  try {
    const r = await api("/fx/usdcad");
    $("fx").textContent = `USD/CAD ${num(r.value.rate, 4)} · Bank of Canada, ${r.value.date}${r.stale ? " · ⚠ stale" : ""}`;
  } catch { $("fx").textContent = "USD/CAD unavailable"; }
}

// ---- navigation ----
const PAGES = { home: loadHome, chart: null, watchlist: loadWatchlist, screener: loadScreener, settings: loadSettings, sources: loadSources };
function route() {
  const [name, arg] = location.hash.slice(1).split("/");
  const page = name in PAGES ? name : "home";
  document.querySelectorAll("main > section").forEach((s) => s.hidden = s.id !== "page-" + page);
  document.querySelectorAll("nav a").forEach((a) => a.hash === "#" + page ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  PAGES[page]?.();
  if (page !== "chart") return;
  const symbol = arg ? decodeURIComponent(arg) : current ? null : localStorage.getItem("symbol") || "SPY";
  if (symbol && symbol !== current?.meta.symbol) load(symbol);
  else if (current) drawWatch();
}
addEventListener("hashchange", route);
route(); loadFx();

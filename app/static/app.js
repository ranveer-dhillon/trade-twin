// All values come from the API; this file formats and draws them, and computes none.
// Remote text goes in through textContent only, never as HTML.
const LC = window.LightweightCharts;
const $ = (id) => document.getElementById(id);
const el = (tag, text, props = {}) => Object.assign(document.createElement(tag), { textContent: text ?? "" }, props);
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const num = (v, d = 2) => v == null ? "N/A" : v.toLocaleString("en-CA", { minimumFractionDigits: d, maximumFractionDigits: d });
const compact = (v) => v == null ? "N/A" : v.toLocaleString("en-CA", { notation: "compact", maximumFractionDigits: 1 });
const priceDigits = (v) => v != null && v < 1 ? 4 : 2;
const when = (s) => s ? new Date(s).toLocaleString("en-CA", { dateStyle: "medium", timeStyle: "short" }) : "never";

async function api(path, options) {
  const r = await fetch("/api" + path, options);
  if (r.status === 204) return null;
  const body = await r.json().catch(() => ({}));
  if (!r.ok) {
    const d = body.detail;
    throw new Error(Array.isArray(d) ? d.map((x) => `${x.loc.at(-1)}: ${x.msg}`).join("; ") : d || `Request failed (${r.status})`);
  }
  return body;
}
const send = (method, data) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
function say(id, text, error = false) { $(id).textContent = text; $(id).classList.toggle("error", error); }
function table(headers, rows, numeric = false) {
  const t = el("table"); if (numeric) t.className = "num";
  const head = t.createTHead().insertRow();
  headers.forEach((h) => head.append(el("th", h, { scope: "col" })));
  const body = t.createTBody();
  rows.forEach((cells) => { const tr = body.insertRow(); cells.forEach((c) => { const td = tr.insertCell(); c instanceof Node ? td.append(c) : td.textContent = c; }); });
  return t;
}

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
  say("chart-msg", m.warning ?? "", !!m.warning);
  $("chart-body").hidden = false;
  $("chart-title").textContent = m.name ? `${m.symbol} · ${m.name}` : m.symbol;
  $("last-price").textContent = `${num(last.close, priceDigits(last.close))} ${m.currency ?? ""}`;
  $("badge").textContent = { current: "✓ Latest close", delayed: "◷ Session in progress, may be delayed 15+ min", stale: `⚠ Stale: missing ${m.expected_session} close` }[m.status];
  $("badge").dataset.status = m.status;
  $("tv").hidden = !m.tradingview_url; if (m.tradingview_url) $("tv").href = m.tradingview_url;
  $("provenance").textContent = `Source: Yahoo Finance via ${m.provider} (unofficial) · last bar ${m.last_bar} · fetched ${when(m.fetched_at)}`;
  drawChart(); drawExecutions();
  $("table").replaceChildren(table(["Date", "Open", "High", "Low", "Close", "SMA 20", "SMA 50", "SMA 200", "Volume", "RSI", "ATR"],
    data.bars.slice(-30).reverse().map((b) => { const d = priceDigits(b.close); return [b.time, num(b.open, d), num(b.high, d), num(b.low, d), num(b.close, d), num(b.sma20, d), num(b.sma50, d), num(b.sma200, d), compact(b.volume), num(b.rsi14, 1), num(b.atr14, d)]; }), true));
}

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
function route() {
  const page = ["chart", "settings", "sources"].find((p) => location.hash === "#" + p) ?? "chart";
  document.querySelectorAll("main > section").forEach((s) => s.hidden = s.id !== "page-" + page);
  document.querySelectorAll("nav a").forEach((a) => a.hash === "#" + page ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  if (page === "settings") loadSettings();
  if (page === "sources") loadSources();
}
addEventListener("hashchange", route);
route(); loadFx(); load(localStorage.getItem("symbol") || "SPY");

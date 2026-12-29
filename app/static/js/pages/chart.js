// Price chart with indicators. Sections under it are panels (see core/registry.js).
import { send } from "../core/api.js";
import { build, css, el, loadStyle, say } from "../core/dom.js";
import { compact, num, price, priceDigits } from "../core/format.js";
import { chartTheme, dataTable, errorState, icon as glyph, loading, segmented, sourceLine, statusBadge } from "../core/ui.js";

export const title = "Chart";
export const nav = "Chart";
export const group = "Research";
export const icon = "chart";
export const styles = true;

const LC = window.LightweightCharts;
const RANGES = { "3M": 63, "6M": 126, "1Y": 252, "2Y": 504, "All": Infinity };
const LINES = [["sma20", "SMA 20", "--ma-1"], ["sma50", "SMA 50", "--ma-2"], ["sma200", "SMA 200", "--ma-3"]];
let range = "6M", leave = () => {};

const MARKUP = `
<h1 class="sr">Chart</h1>
<form id="ticker-form" class="toolbar">
  <div class="grow"><label class="sr" for="ticker">Ticker or company</label>
    <input id="ticker" list="matches" placeholder="AAPL, SHOP.TO, ^GSPC" autocomplete="off" spellcheck="false" required></div>
  <datalist id="matches"></datalist>
  <button class="btn-primary">Load</button>
  <div id="ranges"></div>
</form>
<div id="chart-msg" role="status"></div>
<div id="chart-state"></div>
<div id="chart-body" hidden>
  <div class="quote-head">
    <h2 id="chart-title"></h2><span id="last-price" class="price"></span>
    <span id="badge"></span>
    <div class="end" id="quote-actions">
      <button id="watch" type="button"></button>
      <a id="tv" class="btn btn-quiet" target="_blank" rel="noopener noreferrer">TradingView</a>
    </div>
  </div>
  <div id="provenance"></div>
  <div id="legend" class="legend"></div>
  <div id="chart" class="chart-box" role="img" aria-label="Price chart with moving averages, volume, RSI and ATR. The table below has the same values."></div>
  <p class="muted small">Hollow candle: closed above its open. Prices are adjusted for splits, not dividends.</p>
  <div class="cols">
    <div id="panel-side"></div>
    <section class="section"><details><summary>Last 30 sessions as a table</summary><div id="table"></div></details></section>
  </div>
  <div id="panel-below"></div>
</div>`;

export async function mount(root, params, ctx) {
  const $ = build(root, MARKUP);
  let current = null, chart = null, loadId = 0, timer;
  $("tv").append(glyph("external"));

  const sessions = dataTable({
    label: "Last 30 sessions", key: (b) => b.time,
    columns: [{ key: "time", label: "Date", cell: (b) => b.time, sortable: false },
      ...[["open", "Open", 3], ["high", "High", 3], ["low", "Low", 3], ["close", "Close", 1], ["sma20", "SMA 20", 3], ["sma50", "SMA 50", 3], ["sma200", "SMA 200", 3]]
        .map(([key, label, priority]) => ({ key, label, priority, numeric: true, sortable: false, cell: (b) => num(b[key], priceDigits(b.close)) })),
      { key: "volume", label: "Volume", numeric: true, sortable: false, cell: (b) => compact(b.volume) },
      { key: "rsi14", label: "RSI", numeric: true, sortable: false, cell: (b) => num(b.rsi14, 1) },
      { key: "atr14", label: "ATR", numeric: true, sortable: false, cell: (b) => num(b.atr14, priceDigits(b.close)) }],
  });
  $("table").append(sessions);

  function drawLegend(bar) {
    const d = priceDigits(bar.close);
    const item = (label, value, color) => {
      const s = el("span"); if (color) { const i = el("i"); i.style.background = css(color); s.append(i); }
      s.append(`${label} ${value}`); return s;
    };
    $("legend").replaceChildren(item(bar.time, ""), item("O", num(bar.open, d)), item("H", num(bar.high, d)), item("L", num(bar.low, d)), item("C", num(bar.close, d)),
      ...LINES.map(([k, l, c]) => item(l, num(bar[k], d), c)),
      item("Volume", compact(bar.volume)), item("20-day avg", compact(bar.vol_avg20), "--cmp-5"),
      item("RSI 14", num(bar.rsi14, 1)), item("ATR 14", num(bar.atr14, d)));
  }

  function applyRange() {
    const n = current.bars.length, count = Math.min(RANGES[range], n);
    chart.timeScale().setVisibleLogicalRange({ from: n - count - 0.5, to: n + 2 });
  }

  function drawChart() {
    chart?.remove();
    const { bars, executions } = current, d = priceDigits(bars.at(-1).close);
    chart = LC.createChart($("chart"), chartTheme());
    const quiet = { priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false };
    const points = (key) => bars.map((b) => b[key] == null ? { time: b.time } : { time: b.time, value: b[key] });
    const line = (key, color, pane, extra = {}) => {
      const s = chart.addSeries(LC.LineSeries, { color: css(color), lineWidth: 2, ...quiet, ...extra }, pane);
      s.setData(points(key)); return s;
    };
    const up = css("--candle-up"), down = css("--candle-down");
    const candles = chart.addSeries(LC.CandlestickSeries, {
      upColor: "rgba(0,0,0,0)", borderUpColor: up, wickUpColor: up,
      downColor: down, borderDownColor: down, wickDownColor: down,
      priceFormat: { type: "price", precision: d, minMove: 10 ** -d },
    });
    candles.setData(bars);
    LINES.forEach(([key, , color]) => line(key, color, 0));

    chart.addSeries(LC.HistogramSeries, { color: css("--vol"), priceFormat: { type: "volume" }, ...quiet }, 1).setData(points("volume"));
    line("vol_avg20", "--cmp-5", 1, { priceFormat: { type: "volume" } });
    const rsi = line("rsi14", "--cmp-1", 2, { lastValueVisible: true,
      autoscaleInfoProvider: () => ({ priceRange: { minValue: 10, maxValue: 90 } }) });
    [70, 30].forEach((level) => rsi.createPriceLine({ price: level, color: css("--muted"), lineWidth: 1, lineStyle: LC.LineStyle.Dashed, axisLabelVisible: false }));
    line("atr14", "--cmp-1", 3, { lastValueVisible: true, priceFormat: { type: "price", precision: d, minMove: 10 ** -d } });
    chart.panes().forEach((p, i) => p.setStretchFactor([6, 1.3, 1.5, 1.2][i]));

    ["", "Volume, 20-day avg", "RSI 14", "ATR 14"].forEach((text, i) => text && LC.createTextWatermark(chart.panes()[i],
      { horzAlign: "left", vertAlign: "top", lines: [{ text, color: css("--muted"), fontSize: 11 }] }));

    // Pin a weekend or holiday date to the next bar so it is still visible.
    const markers = executions.flatMap((e) => {
      const bar = bars.find((b) => b.time >= e.date);
      if (!bar || e.date < bars[0].time) return [];
      const entry = e.side === "entry";
      return [{ time: bar.time, position: entry ? "belowBar" : "aboveBar",
        shape: entry ? "arrowUp" : "arrowDown", color: css("--text"), text: `${entry ? "Entry" : "Exit"} ${price(e.price)}` }];
    }).sort((a, b) => a.time < b.time ? -1 : a.time > b.time ? 1 : 0);
    LC.createSeriesMarkers(candles, markers);

    const byTime = new Map(bars.map((b) => [b.time, b]));
    chart.subscribeCrosshairMove((p) => drawLegend(byTime.get(p.time) ?? bars.at(-1)));
    drawLegend(bars.at(-1));
    applyRange();
  }

  const isWatched = async (symbol) => (await ctx.api("/watchlist")).some((w) => w.symbol === symbol);
  async function drawWatch() {
    const symbol = current.meta.symbol, on = await isWatched(symbol).catch(() => false);
    if (current?.meta.symbol !== symbol) return;
    $("watch").replaceChildren(glyph("star"), on ? "On watchlist" : "Add to watchlist");
    $("watch").setAttribute("aria-pressed", on);
  }
  $("watch").onclick = async () => {
    const symbol = current.meta.symbol;
    try {
      if (await isWatched(symbol)) await ctx.api("/watchlist/" + encodeURIComponent(symbol), { method: "DELETE" });
      else await ctx.api("/watchlist", send("POST", { symbol }));
      ctx.bus.emit("watchlist:changed", { symbol });
      await drawWatch();
    } catch (e) { say($("chart-msg"), e.message, true); }
  };

  // A PNG of the chart as drawn, for panels that keep a record of it (the journal).
  const snapshot = () => new Promise((done) => chart ? chart.takeScreenshot().toBlob(done, "image/png") : done(null));

  const panels = [];
  for (const [name, panel] of ctx.panels) {
    const box = el("section", "", { id: "panel-" + name, className: "section" });
    $(panel.slot === "side" ? "panel-side" : "panel-below").append(box);
    if (panel.styles) loadStyle(`panels/${name}`);
    try { panels.push([name, panel.create(box, { ctx, snapshot, reload: () => load(current.meta.symbol) })]); }
    catch (e) { console.error(name, e); }
  }

  async function load(symbol) {
    const id = ++loadId;
    say($("chart-msg"), "");
    $("chart-state").replaceChildren(loading(`Loading ${symbol}`, 4));
    let data;
    try { data = await ctx.api("/chart/" + encodeURIComponent(symbol)); }
    catch (e) {
      if (id !== loadId) return;
      current = null; $("chart-body").hidden = true;  // never leave another ticker's chart under an error
      $("chart-state").replaceChildren(...(e.message ? [errorState(e.message, { title: `No chart for ${symbol}`, onRetry: () => load(symbol) })] : []));
      return;
    }
    if (id !== loadId || ctx.signal.aborted) return;
    current = data;
    const m = data.meta, last = data.bars.at(-1);
    $("chart-state").replaceChildren();
    $("ticker").value = m.symbol;
    localStorage.setItem("symbol", m.symbol);
    history.replaceState(null, "", ctx.href("chart", m.symbol));
    say($("chart-msg"), m.warning ?? "", !!m.warning);
    $("chart-body").hidden = false;
    $("chart-title").textContent = m.name ? `${m.symbol} · ${m.name}` : m.symbol;
    $("last-price").textContent = price(last.close, m.currency);
    $("badge").replaceChildren(statusBadge(m.status, { current: "Latest close", delayed: "Session in progress, may be delayed 15+ min", stale: `Stale: missing ${m.expected_session} close` }[m.status]));
    $("tv").hidden = !m.tradingview_url; if (m.tradingview_url) $("tv").href = m.tradingview_url;
    $("provenance").replaceChildren(sourceLine({ source: `Yahoo Finance via ${m.provider} (unofficial)`, detail: `last bar ${m.last_bar}`, fetched_at: m.fetched_at }));
    drawChart(); drawWatch();
    for (const [name, panel] of panels) {
      try { panel.update(data); } catch (e) { console.error(name, e); }
    }
    sessions.setRows(data.bars.slice(-30).reverse());
  }

  $("ranges").append(segmented(Object.keys(RANGES), range, (r) => { range = r; if (current) applyRange(); }, { label: "Date range" }));
  $("ticker-form").onsubmit = (e) => { e.preventDefault(); load($("ticker").value); };
  $("ticker").oninput = (e) => {
    if (e.inputType === undefined || e.inputType === "insertReplacementText") return;  // picked from the list
    clearTimeout(timer);
    const q = $("ticker").value.trim();
    if (q.length < 2) return;
    timer = setTimeout(async () => {
      try { $("matches").replaceChildren(...(await ctx.api("/search?q=" + encodeURIComponent(q))).results.map((r) => el("option", r.name, { value: r.symbol }))); }
      catch { $("matches").replaceChildren(); }  // typing a ticker still works; Data sources shows the error
    }, 250);
  };

  const offTheme = ctx.bus.on("theme:changed", () => current && drawChart());
  leave = () => { offTheme(); clearTimeout(timer); loadId++; chart?.remove(); chart = null; };

  await load(params.arg || localStorage.getItem("symbol") || "SPY");
}

export function unmount() { leave(); leave = () => {}; }

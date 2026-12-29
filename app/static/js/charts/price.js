// The candle chart used by the chart and grid pages. Draws what the server computed.
import { css, el } from "../core/dom.js";
import { compact, num, price, priceDigits } from "../core/format.js";
import { chartTheme } from "../core/ui.js";

export const LINES = [["sma20", "20 average", "--ma-1"], ["sma50", "50 average", "--ma-2"], ["sma200", "200 average", "--ma-3"]];
export const RANGES = ["3M", "6M", "1Y", "2Y", "All"];
const COUNT = { "1d": { "3M": 63, "6M": 126, "1Y": 252, "2Y": 504 }, "1w": { "3M": 13, "6M": 26, "1Y": 52, "2Y": 104 } };
export const KIND = { support: "Support", resistance: "Resistance", note: "Note" };
export const defaultShow = (small) => ({ sma20: true, sma50: true, sma200: true, volume: true, rsi: !small, atr: !small, trades: true, levels: true });

export function drawPrice(holder, { bars, executions = [], levels = [], show, onMove }) {
  const LC = window.LightweightCharts;
  const chart = LC.createChart(holder, chartTheme());
  const d = priceDigits(bars.at(-1).close), priceFormat = { type: "price", precision: d, minMove: 10 ** -d };
  const quiet = { priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false };
  const points = (key) => bars.map((b) => b[key] == null ? { time: b.time } : { time: b.time, value: b[key] });
  const line = (key, color, pane, extra = {}) => {
    const s = chart.addSeries(LC.LineSeries, { color: css(color), lineWidth: 2, ...quiet, ...extra }, pane);
    s.setData(points(key));
    return s;
  };
  const up = css("--candle-up"), down = css("--candle-down");
  const candles = chart.addSeries(LC.CandlestickSeries, {
    upColor: "rgba(0,0,0,0)", borderUpColor: up, wickUpColor: up,
    downColor: down, borderDownColor: down, wickDownColor: down, priceFormat,
  });
  candles.setData(bars);
  LINES.forEach(([key, , color]) => show[key] && line(key, color, 0));

  const labels = [];
  let pane = 0;
  if (show.volume) {
    pane += 1;
    chart.addSeries(LC.HistogramSeries, { color: css("--vol"), priceFormat: { type: "volume" }, ...quiet }, pane).setData(points("volume"));
    line("vol_avg20", "--cmp-5", pane, { priceFormat: { type: "volume" } });
    labels.push([pane, "Volume, 20-bar average"]);
  }
  if (show.rsi) {
    pane += 1;
    const rsi = line("rsi14", "--cmp-1", pane, { lastValueVisible: true, autoscaleInfoProvider: () => ({ priceRange: { minValue: 10, maxValue: 90 } }) });
    [70, 30].forEach((level) => rsi.createPriceLine({ price: level, color: css("--muted"), lineWidth: 1, lineStyle: LC.LineStyle.Dashed, axisLabelVisible: false }));
    labels.push([pane, "RSI 14"]);
  }
  if (show.atr) {
    pane += 1;
    line("atr14", "--cmp-1", pane, { lastValueVisible: true, priceFormat });
    labels.push([pane, "ATR 14"]);
  }
  chart.panes().forEach((p, i) => p.setStretchFactor(i ? 1.4 : 6));
  labels.forEach(([i, text]) => LC.createTextWatermark(chart.panes()[i],
    { horzAlign: "left", vertAlign: "top", lines: [{ text, color: css("--muted"), fontSize: 11 }] }));

  // The list under the chart has the full text; here it is cut so it does not cover the candles.
  const roomy = holder.clientWidth >= 500, short = (t) => t.length > 24 ? t.slice(0, 23).trimEnd() + "\u2026" : t;
  if (show.levels) {
    const style = { support: LC.LineStyle.Solid, resistance: LC.LineStyle.Dashed, note: LC.LineStyle.Dotted };
    for (const l of levels) {
      candles.createPriceLine({ price: l.price, color: css("--text"), lineWidth: 1, lineStyle: style[l.kind], axisLabelVisible: true,
        title: roomy && l.label ? short(`${KIND[l.kind]}: ${l.label}`) : KIND[l.kind] });
    }
  }
  const trades = new Map();  // bar date -> the trades drawn on it
  if (show.trades) {
    // A date without a bar (weekend, or inside a week) is drawn on the next bar so it stays visible.
    for (const e of executions) {
      const bar = e.date >= bars[0].time && bars.find((b) => b.time >= e.date);
      if (bar) trades.set(bar.time, [...trades.get(bar.time) ?? [], e]);
    }
    const markers = [...trades].sort(([a], [b]) => a < b ? -1 : 1).flatMap(([time, list]) => ["entry", "exit"].flatMap((side) => {
      const own = list.filter((e) => e.side === side);
      if (!own.length) return [];
      const entry = side === "entry";
      return [{ time, position: entry ? "belowBar" : "aboveBar", shape: entry ? "arrowUp" : "arrowDown", color: css("--text"),
        text: own.length > 1 ? `${own.length} ${entry ? "entries" : "exits"}` : `${entry ? "Entry" : "Exit"} ${price(own[0].price)}` }];
    }));
    const drawn = LC.createSeriesMarkers(candles, markers);
    // Labels that would run into a newer one are left off; the arrow stays and the legend names the trade.
    chart.timeScale().subscribeVisibleLogicalRangeChange(() => {
      const taken = {};
      drawn.setMarkers(markers.toReversed().map((m) => {
        const x = chart.timeScale().timeToCoordinate(m.time);
        if (x == null) return m;
        if (taken[m.position] - x < 80) return { ...m, text: "" };
        taken[m.position] = x;
        return m;
      }).reverse());
    });
  }

  const byTime = new Map(bars.map((b) => [b.time, b]));
  if (onMove) {
    const moved = (p) => onMove(byTime.get(p.time) ?? null, p, candles);
    chart.subscribeCrosshairMove(moved);
    chart.subscribeClick(moved);  // a tap on a phone does not move the crosshair
  }

  const setRange = (range, tf) => {
    const n = bars.length, count = Math.min(COUNT[tf][range] ?? n, n);
    chart.timeScale().setVisibleLogicalRange({ from: n - count - 0.5, to: n + 2 });
  };
  return { chart, candles, bars, trades, setRange, panes: pane, remove: () => chart.remove() };
}

export function drawLegend(box, bar, show, tf, trades) {
  const d = priceDigits(bar.close);
  const item = (label, value, color) => {
    const s = el("span");
    if (color) { const i = el("i"); i.style.background = css(color); s.append(i); }
    s.append(value == null ? label : `${label} ${value}`);
    return s;
  };
  const when = tf === "1w" ? `Week to ${bar.time}${bar.complete === false ? " (unfinished)" : ""}` : bar.time;
  box.replaceChildren(item(when), item("O", num(bar.open, d)), item("H", num(bar.high, d)), item("L", num(bar.low, d)), item("C", num(bar.close, d)),
    ...LINES.filter(([k]) => show[k]).map(([k, l, c]) => item(l, num(bar[k], d), c)),
    ...(show.volume ? [item("Volume", compact(bar.volume)), item("average", compact(bar.vol_avg20), "--cmp-5")] : []),
    ...(show.rsi ? [item("RSI 14", num(bar.rsi14, 1))] : []), ...(show.atr ? [item("ATR 14", num(bar.atr14, d))] : []),
    ...(trades?.get(bar.time) ?? []).map((e) => item(e.side === "entry" ? "Entry" : "Exit", price(e.price))));
}

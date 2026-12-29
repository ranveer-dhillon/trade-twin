// Formatting only. Every number is computed on the server.
export const num = (v, d = 2) => v == null ? "N/A" : v.toLocaleString("en-CA", { minimumFractionDigits: d, maximumFractionDigits: d });
export const compact = (v) => v == null ? "N/A" : v.toLocaleString("en-CA", { notation: "compact", minimumSignificantDigits: 1, maximumSignificantDigits: 4 });
export const priceDigits = (v) => v != null && v < 1 ? 4 : 2;
export const price = (v, currency) => v == null ? "N/A" : num(v, priceDigits(v)) + (currency ? " " + currency : "");
// A UTC timestamp in this device's time zone, with the zone named.
export const when = (s) => s ? new Date(s).toLocaleString("en-CA", { year: "numeric", month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short" }) : "never";

const UNITS = {
  "%": (v) => num(v, 1) + "%", x: (v) => num(v), n: (v) => num(v, 1), price: (v) => num(v, priceDigits(v)), money: compact,
};
export const fmt = (v, unit) => v == null ? "N/A" : UNITS[unit](v);
export const PROVIDER = { yfinance: "Yahoo Finance, yfinance library", yahoo_chart: "Yahoo Finance chart data" };
export const SETUP = { pullback: "Pullback", breakout: "Breakout" };

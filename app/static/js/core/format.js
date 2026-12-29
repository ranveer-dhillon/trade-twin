// Formatting only. Every number is computed on the server.
export const num = (v, d = 2) => v == null ? "N/A" : v.toLocaleString("en-CA", { minimumFractionDigits: d, maximumFractionDigits: d });
export const compact = (v) => v == null ? "N/A" : v.toLocaleString("en-CA", { notation: "compact", maximumFractionDigits: 1 });
export const priceDigits = (v) => v != null && v < 1 ? 4 : 2;
export const price = (v, currency) => v == null ? "N/A" : num(v, priceDigits(v)) + (currency ? " " + currency : "");
// A UTC timestamp in this device's time zone, with the zone named.
export const when = (s) => s ? new Date(s).toLocaleString("en-CA", { year: "numeric", month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short" }) : "never";
// Market direction: always paired with an arrow and a sign.
export const move = (v) => v == null ? "N/A" : `${v > 0 ? "▲ +" : v < 0 ? "▼ " : ""}${num(v)}%`;

const UNITS = {
  "%": (v) => num(v, 1) + "%", x: (v) => num(v), n: (v) => num(v, 1), price: (v) => num(v, priceDigits(v)), money: compact,
};
export const fmt = (v, unit) => v == null ? "N/A" : UNITS[unit](v);
export const SETUP = { pullback: "Pullback", breakout: "Breakout" };

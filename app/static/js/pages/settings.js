import { send } from "../core/api.js";
import { build, el, say } from "../core/dom.js";
import { check, errorState, field, input, loading, pageHeader, select } from "../core/ui.js";

export const title = "Settings";
export const nav = "Settings";
export const group = "System";
export const icon = "settings";
export const styles = true;

const LISTS = ["markets", "setups"];
const MARKUP = `
<div id="head"></div>
<div id="settings-state"></div>
<form id="settings-form" class="settings" hidden>
  <fieldset><legend>Account and risk</legend><div id="account"></div>
    <p class="muted small">Used to size trade plans and to show open risk. Nothing is sized until you enter your account size. Prices in another currency are converted at the Bank of Canada rate.</p>
  </fieldset>
  <fieldset><legend>Scanner and watchlist</legend><div id="markets" class="checks"></div><div id="setups"></div>
    <p class="muted small">Your default scanner lists, and which setups the watchlist and scanner flag.</p>
  </fieldset>
  <fieldset><legend>Price data</legend><div id="prices"></div>
    <p class="muted small">Applies the next time a ticker is refreshed.</p>
  </fieldset>
  <div class="toolbar"><button class="btn-primary">Save settings</button><p id="settings-msg" role="status"></p></div>
</form>`;

export async function mount(root, params, ctx) {
  const $ = build(root, MARKUP), form = $("settings-form");
  $("head").append(pageHeader("Settings"));
  const number = (name, props) => input({ name, type: "number", step: "any", ...props });
  $("account").append(
    field("Account currency", select(["CAD", "USD"], null, { name: "account_currency" })),
    field("Account size", number("account_size", { min: 1, max: 10_000_000_000, placeholder: "Not set" })),
    field("Risk per trade (%)", number("risk_per_trade_pct", { min: 0.01, max: 10, required: true })),
    field("Usual holding period (trading sessions)", number("holding_sessions", { min: 1, max: 250, step: 1, required: true }), { hint: "Plans warn when earnings fall inside it." }));
  $("markets").append(
    check("US stocks", { name: "markets", value: "US" }), check("TSX stocks", { name: "markets", value: "TSX" }),
    check("Pullbacks in uptrends", { name: "setups", value: "pullback" }), check("Breakouts on high volume", { name: "setups", value: "breakout" }));
  $("setups").append(field("Breakout volume, × 20-day average", number("breakout_volume_multiple", { min: 1, max: 10, required: true })));
  $("prices").append(
    field("Primary provider", select([{ value: "yfinance", label: "yfinance" }, { value: "yahoo_chart", label: "Yahoo chart endpoint" }], null, { name: "price_provider" })),
    check("Try the other provider if the first fails", { name: "use_fallback_provider" }),
    field("Years of history", number("history_years", { min: 2, max: 20, step: 1, required: true })));
  for (const id of ["account", "setups", "prices"]) $(id).style.cssText = "display:grid;gap:var(--s3)";

  // What the form showed when last filled: only fields changed since then are sent.
  let shown = {};
  const read = () => {
    const f = new FormData(form), out = { account_currency: f.get("account_currency"), price_provider: f.get("price_provider"), use_fallback_provider: f.has("use_fallback_provider") };
    LISTS.forEach((k) => out[k] = f.getAll(k));
    ["account_size", "risk_per_trade_pct", "holding_sessions", "breakout_volume_multiple", "history_years"].forEach((k) => out[k] = f.get(k) === "" ? null : +f.get(k));
    return out;
  };
  const fill = (s) => {
    for (const [k, v] of Object.entries(s)) {
      if (LISTS.includes(k)) form.querySelectorAll(`[name=${k}]`).forEach((c) => c.checked = v.includes(c.value));
      else if (!form.elements[k]) continue;
      else if (typeof v === "boolean") form.elements[k].checked = v;
      else form.elements[k].value = v ?? "";
    }
    shown = read();
  };

  form.onsubmit = async (e) => {
    e.preventDefault();
    const changed = Object.fromEntries(Object.entries(read()).filter(([k, v]) => JSON.stringify(v) !== JSON.stringify(shown[k])));
    say($("settings-msg"), "");
    try { fill(await ctx.api("/settings", send("PATCH", changed))); say($("settings-msg"), "Saved."); }
    catch (err) { say($("settings-msg"), err.message, true); }
  };

  form.oninput = () => say($("settings-msg"), "");

  async function load() {
    $("settings-state").replaceChildren(loading("Loading settings", 5));
    try {
      fill(await ctx.api("/settings"));
      form.hidden = false;
      $("settings-state").replaceChildren();
    } catch (e) { if (!ctx.signal.aborted) $("settings-state").replaceChildren(errorState(e.message, { onRetry: load })); }
  }
  await load();
}

import { send } from "../core/api.js";
import { build, say } from "../core/dom.js";

export const title = "Settings";
export const nav = "Settings";
export const styles = true;

const LISTS = ["markets", "setups"];
const MARKUP = `
<h1>Settings</h1>
<form id="settings-form" class="settings">
  <fieldset><legend>Account and risk</legend>
    <label>Account currency <select name="account_currency"><option>CAD</option><option>USD</option></select></label>
    <label>Account size <input name="account_size" type="number" min="1" step="any" placeholder="Not set"></label>
    <label>Risk per trade (%) <input name="risk_per_trade_pct" type="number" min="0.01" max="10" step="any" required></label>
    <p class="muted small">Used by position sizing in Milestone 3. Account size stays blank until you enter it.</p>
  </fieldset>
  <fieldset><legend>Markets and setups</legend>
    <label class="check"><input type="checkbox" name="markets" value="US"> US stocks</label>
    <label class="check"><input type="checkbox" name="markets" value="TSX"> TSX stocks</label>
    <label class="check"><input type="checkbox" name="setups" value="pullback"> Pullbacks in uptrends</label>
    <label class="check"><input type="checkbox" name="setups" value="breakout"> Breakouts on high volume</label>
    <label>Breakout volume, × 20-day average <input name="breakout_volume_multiple" type="number" min="1" max="10" step="any" required></label>
    <p class="muted small">Your default screener lists, and which setups the watchlist and screener flag.</p>
  </fieldset>
  <fieldset><legend>Price data</legend>
    <label>Primary provider <select name="price_provider"><option value="yfinance">yfinance</option><option value="yahoo_chart">Yahoo chart endpoint</option></select></label>
    <label class="check"><input type="checkbox" name="use_fallback_provider"> Try the other provider if the first fails</label>
    <label>Years of history <input name="history_years" type="number" min="2" max="20" step="1" required></label>
    <p class="muted small">Applies the next time a ticker is refreshed.</p>
  </fieldset>
  <div class="row"><button>Save settings</button><span id="settings-msg" role="status"></span></div>
</form>`;

export async function mount(root, params, ctx) {
  const $ = build(root, MARKUP), form = $("settings-form");
  form.onsubmit = async (e) => {
    e.preventDefault();
    const f = new FormData(form), out = { account_currency: f.get("account_currency"), price_provider: f.get("price_provider"), use_fallback_provider: f.has("use_fallback_provider") };
    LISTS.forEach((k) => out[k] = f.getAll(k));
    ["account_size", "risk_per_trade_pct", "breakout_volume_multiple", "history_years"].forEach((k) => out[k] = f.get(k) === "" ? null : +f.get(k));
    try { await ctx.api("/settings", send("PUT", out)); say($("settings-msg"), "Saved."); }
    catch (err) { say($("settings-msg"), err.message, true); }
  };
  form.inert = true;  // edits made before the saved values arrive would be overwritten
  try {
    const s = await ctx.api("/settings");
    for (const [k, v] of Object.entries(s)) {
      if (LISTS.includes(k)) form.querySelectorAll(`[name=${k}]`).forEach((c) => c.checked = v.includes(c.value));
      else if (typeof v === "boolean") form.elements[k].checked = v;
      else form.elements[k].value = v ?? "";
    }
    form.inert = false;
  } catch (e) { say($("settings-msg"), e.message, true); }
}

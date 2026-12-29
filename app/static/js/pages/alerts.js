import { send } from "../core/api.js";
import { el, say } from "../core/dom.js";
import { when } from "../core/format.js";
import { button, check, dataTable, errorState, field, input, loading, notice, pageHeader, section, select, toast } from "../core/ui.js";
import { askPermission, permission } from "../ext/notify.js";

export const title = "Alerts";
export const nav = "Alerts";
export const group = "System";
export const icon = "bell";
export const styles = true;

const KINDS = [
  { value: "price", label: "Price" }, { value: "rsi", label: "RSI 14" }, { value: "sma", label: "Close crosses an average" },
  { value: "volume", label: "Volume multiple" }, { value: "pullback", label: "Pullback setup" }, { value: "breakout", label: "Breakout setup" }];
const NUMBER = { price: "Price", rsi: "RSI level", volume: "Times the 20-day average" };

export async function mount(root, { query }, ctx) {
  /* ---------- notifications ---------- */
  const notify = el("div");
  function drawNotify() {
    const state = permission();
    const text = {
      insecure: "Browser notifications need localhost or https, so this address cannot show them. New alerts appear inside the app instead.",
      unsupported: "This browser cannot show notifications. New alerts appear inside the app instead.",
      denied: "Notifications are blocked for this site. Allow them in the browser's site settings. Until then new alerts appear inside the app.",
      granted: "Browser notifications are on. They arrive while a Swingdesk tab is open.",
      default: "Browser notifications are off. New alerts appear inside the app.",
    }[state];
    const line = el("div", "", { className: "toolbar" });
    line.append(el("p", text, { className: "muted small" }));
    if (state === "default") line.append(button("Turn on notifications", { icon: "bell", onClick: async () => { await askPermission(); drawNotify(); } }));
    notify.replaceChildren(line);
  }

  /* ---------- new alert ---------- */
  const symbol = input({ name: "symbol", required: true, autocomplete: "off", spellcheck: false, value: query.new ?? "", placeholder: "AAPL, SHOP.TO" });
  symbol.setAttribute("list", "alert-tickers");
  const suggestions = el("datalist", "", { id: "alert-tickers" });
  let timer;
  symbol.oninput = (e) => {
    clearTimeout(timer);
    const q = symbol.value.trim();
    if (e.inputType === undefined || e.inputType === "insertReplacementText" || q.length < 2) return;
    timer = setTimeout(async () => {
      try { suggestions.replaceChildren(...(await ctx.api("/search?q=" + encodeURIComponent(q))).results.map((r) => el("option", r.name, { value: r.symbol }))); }
      catch { suggestions.replaceChildren(); }  // typing a ticker still works
    }, 300);
  };
  const kind = select(KINDS, "price");
  const op = select([{ value: "above", label: "At or above" }, { value: "below", label: "At or below" }], "above");
  const period = select([{ value: "20", label: "20-day" }, { value: "50", label: "50-day" }, { value: "200", label: "200-day" }], "50");
  const value = input({ type: "number", step: "any", min: 0, inputMode: "decimal", value: query.price ?? "" });
  const opField = field("Direction", op), periodField = field("Average", period), valueField = field("Price", value);
  const repeat = check("Keep watching after it fires");
  const message = el("p", "", { className: "muted small" });
  message.setAttribute("role", "status");
  function fields() {
    const k = kind.value;
    opField.hidden = !["price", "rsi", "sma"].includes(k);
    periodField.hidden = k !== "sma";
    valueField.hidden = !(k in NUMBER);
    value.required = k in NUMBER;
    valueField.querySelector("label").textContent = NUMBER[k] ?? "";
    [...op.options].forEach((o, i) => o.textContent = k === "sma" ? ["Crosses above", "Crosses below"][i] : ["At or above", "At or below"][i]);
    valueField.setError("");
  }
  kind.onchange = () => { value.value = { rsi: "70", volume: "2" }[kind.value] ?? ""; fields(); };
  fields();

  const form = el("form", "", { className: "alert-form" });
  const add = button("Add alert", { variant: "primary", type: "submit" });
  const controls = el("div", "", { className: "toolbar" });
  controls.append(field("Ticker", symbol), suggestions, field("Condition", kind), opField, periodField, valueField, repeat, add);
  form.append(controls, message);
  form.oninput = () => say(message, "");
  form.addEventListener("invalid", () => say(message, ""), true);
  form.onsubmit = async (e) => {
    e.preventDefault();
    if (add.disabled) return;
    const k = kind.value, number = Number(value.value);
    const condition = k === "price" ? { op: op.value, price: number }
      : k === "rsi" ? { metric: "rsi", op: op.value, level: number }
      : k === "sma" ? { metric: "sma", op: op.value, period: Number(period.value) }
      : k === "volume" ? { metric: "volume", multiple: number }
      : { setup: k };
    const sent = { kind: k === "price" ? "price" : ["pullback", "breakout"].includes(k) ? "setup" : "indicator",
      symbol: symbol.value.trim(), condition, repeat: repeat.querySelector("input").checked };
    add.disabled = true;
    say(message, "Adding the alert");
    try {
      const made = await ctx.api("/alerts", { ...send("POST", sent), timeout: 60000 });
      say(message, `Alert added for ${made.symbol}. ${made.note ?? ""}`);
      load();
    } catch (err) { say(message, err.message, true); }
    add.disabled = false;
  };

  /* ---------- alerts and history ---------- */
  const state = (a) => a.status === "paused" ? "Paused" : a.status === "triggered" ? "Fired" : a.already_true ? "Waiting to reset" : "Active";
  async function change(a, body) {
    try { await ctx.api("/alerts/" + a.id, { ...send("PATCH", body), timeout: 60000 }); load(); }
    catch (e) { toast(e.message, { tone: "error" }); }
  }
  const alerts = dataTable({
    label: "Alerts", key: (a) => `${a.symbol} alert: ${a.description}`,  // also names the actions button href: (a) => ctx.href("chart", a.symbol),
    empty: "No alerts yet. Add one above to be told when a price or setup is reached.",
    columns: [
      { key: "symbol", label: "Ticker", cell: (a) => [el("b", a.symbol), el("small", a.name ?? "")], value: (a) => a.symbol },
      { key: "status", label: "Status", priority: 1, cell: state, value: state },
      { key: "description", label: "Condition", wide: true, cell: (a) => a.description + (a.repeat ? ", repeats" : "") },
      { key: "checked", label: "Checked", cell: (a) => a.last_checked_at ? when(a.last_checked_at) : "Not yet", value: (a) => a.last_checked_at },
      { key: "fired", label: "Last fired", cell: (a) => a.last_triggered ? when(a.last_triggered) : "Never", value: (a) => a.last_triggered },
      { key: "note", label: "Note", wide: true, cell: (a) => a.note ?? "" },
    ],
    actions: (a) => [
      a.status === "active" ? { label: "Pause", onSelect: () => change(a, { status: "paused" }) }
        : { label: "Resume", onSelect: () => change(a, { status: "active" }) },
      { label: a.repeat ? "Fire only once" : "Keep watching after firing", onSelect: () => change(a, { repeat: !a.repeat }) },
      { label: "Delete", confirm: `Delete the ${a.symbol} alert and its history?`, onSelect: async () => {
        try { await ctx.api("/alerts/" + a.id, { method: "DELETE" }); load(); }
        catch (e) { toast(e.message, { tone: "error" }); }
      } }],
  });
  const history = dataTable({
    label: "Alert history", key: (e) => e.id, href: (e) => ctx.href("chart", e.symbol), pageSize: 25,
    empty: "Nothing has fired yet.",
    columns: [
      { key: "symbol", label: "Ticker", value: (e) => e.symbol },
      { key: "at", label: "Fired", priority: 1, cell: (e) => when(e.at) + (e.seen_at ? "" : " · New"), value: (e) => e.at },
      { key: "message", label: "What happened", wide: true },
    ],
  });

  const listBox = el("div"), historyBox = el("div");
  listBox.append(loading("Loading alerts"));
  const checkNow = button("Check now", { onClick: async () => {
    checkNow.disabled = true;
    try {
      const r = await ctx.api("/alerts/check", { method: "POST", timeout: 120000 });
      toast(`Checked ${r.checked} ${r.checked === 1 ? "alert" : "alerts"}. ${r.fired} fired.`);
      await load();
      ctx.bus.emit("alerts:changed");
    } catch (e) { toast(e.message, { tone: "error" }); }
    checkNow.disabled = false;
  } });

  root.append(pageHeader("Alerts", { actions: checkNow }),
    notice("Alerts are checked only while Swingdesk is running. Price alerts compare the latest downloaded price, which can be 15 minutes or more behind, asked at most every 15 minutes during market hours. Indicator and setup alerts use completed sessions only. An alert fires at most once per trading day.", { tone: "info" }),
    notify, section("New alert", {}, form), section("Your alerts", {}, listBox), section("History", {}, historyBox));
  drawNotify();

  async function load() {
    try {
      const [list, events] = await Promise.all([ctx.api("/alerts"), ctx.api("/alerts/events?limit=200")]);
      alerts.setRows(list);
      history.setRows(events);
      listBox.replaceChildren(alerts);
      historyBox.replaceChildren(history);
      const unseen = events.filter((e) => !e.seen_at).map((e) => e.id);
      if (unseen.length) {
        await ctx.api("/alerts/events/seen", send("POST", { ids: unseen }));
        ctx.bus.emit("alerts:changed");
      }
    } catch (e) {
      if (ctx.signal.aborted) return;
      listBox.replaceChildren(errorState(e.message, { onRetry: load }));
      historyBox.replaceChildren();
    }
  }
  await load();
}

// Command palette: tickers, pages and actions, by keyboard or touch.
import { send } from "../core/api.js";
import { el, loadStyle } from "../core/dom.js";
import { parse } from "../core/router.js";
import { dialog, fullscreen, icon, toast } from "../core/ui.js";
import { occupied } from "./shortcuts.js";

const RECENT = "palette.recent";
const GROUP = { held: "Held", watchlist: "Watchlist" };
const recent = () => { try { return JSON.parse(localStorage.getItem(RECENT)) ?? []; } catch { return []; } };

function remember() {
  const { page, arg } = parse(location.hash);
  if (!arg || !["chart", "research", "replay"].includes(page)) return;
  const symbol = arg.toUpperCase();
  if (!/^\^?[A-Z0-9.\-]{1,15}$/.test(symbol)) return;
  localStorage.setItem(RECENT, JSON.stringify([symbol, ...recent().filter((s) => s !== symbol)].slice(0, 6)));
}

export function start({ api, bus, navigate, pages }) {
  loadStyle("ext/palette");
  addEventListener("hashchange", remember);
  remember();
  let box = null;

  const mac = /Mac|iP(hone|ad)/.test(navigator.platform);
  const field = el("button", "", { type: "button", className: "palette-field", onclick: () => open() });
  field.append(icon("search"), el("span", "Search tickers, pages, actions"), el("kbd", mac ? "⌘K" : "Ctrl K"));
  document.getElementById("global-search")?.append(field);

  async function watch(symbol) {
    try {
      await api("/watchlist", send("POST", { symbol }));
      toast(`${symbol} added to the watchlist.`);
      bus.emit("watchlist:changed", { symbol });
    } catch (e) { toast(e.message, { tone: "error" }); }
  }
  async function scan() {
    try {
      const s = await api("/settings");
      await api("/scan", send("POST", { lists: [...s.markets.map((m) => m === "US" ? "sp500" : "tsx"), "watchlist"] }));
      toast("Downloading prices for the scanner. Progress shows on the Scanner page.");
    } catch (e) { toast(e.message, { tone: e.status === 409 ? "info" : "error" }); }
    navigate("screener");
  }
  async function checkAlerts() {
    try {
      const r = await api("/alerts/check", { method: "POST", timeout: 120000 });
      toast(`Checked ${r.checked} ${r.checked === 1 ? "alert" : "alerts"}. ${r.fired} fired.`);
      bus.emit("alerts:changed");
    } catch (e) { toast(e.message, { tone: "error" }); }
  }
  function theme() {
    const root = document.documentElement;
    const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    const next = dark ? "light" : "dark";
    root.dataset.theme = next;
    localStorage.setItem("theme", next);
    document.querySelector("#top-actions [aria-haspopup=menu]")?.replaceChildren(icon(dark ? "sun" : "moon"));
    bus.emit("theme:changed");
  }

  const forTicker = (s) => [
    pages.has("alerts") && { label: `Set an alert for ${s}`, glyph: "bell", run: () => navigate("alerts", null, { new: s }) },
    pages.has("plans") && !s.startsWith("^") && { label: `Plan a trade in ${s}`, glyph: "plan", run: () => navigate("plans", null, { new: s }) },
    { label: `Add ${s} to the watchlist`, glyph: "star", run: () => watch(s) },
    pages.has("research") && { label: `Research ${s}`, glyph: "search", run: () => navigate("research", s) },
  ].filter(Boolean);

  const general = () => [
    pages.has("plans") && { label: "New trade plan", glyph: "plan", run: () => navigate("plans") },
    pages.has("alerts") && { label: "Add an alert", glyph: "bell", run: () => navigate("alerts") },
    { label: "Run a scan", glyph: "scan", run: scan },
    { label: "Check alerts now", glyph: "bell", run: checkAlerts },
    { label: "Switch light or dark theme", glyph: "moon", run: theme },
    pages.has("backup") && { label: "Back up or export data", glyph: "download", run: () => navigate("backup") },
    { label: "Show keyboard shortcuts", glyph: "info", run: () => bus.emit("shortcuts:help") },
  ].filter(Boolean);

  const allPages = () => [...pages].filter(([name, p]) => p.nav && name !== "login")
    .map(([name, p]) => ({ label: p.nav, glyph: p.icon ?? "file", run: () => navigate(name) }));

  const ticker = (symbol, name, tag) => ({ label: symbol, sub: name, tag, symbol, glyph: "chart", run: () => navigate("chart", symbol) });

  // [[heading, items]] for the text typed and the tickers found for it.
  function sections(q, found) {
    if (!q) {
      const last = localStorage.getItem("symbol");
      return [["Recent tickers", recent().map((s) => ticker(s))], [last && `For ${last}`, last ? forTicker(last) : []],
        ["Actions", general()], ["Pages", allPages()]];
    }
    const words = q.toLowerCase().split(/\s+/);
    const match = (i) => words.every((w) => i.label.toLowerCase().includes(w));
    const commands = [["Pages", allPages().filter(match)], ["Actions", general().filter(match)]];
    const tickers = found.map((r) => ticker(r.symbol, r.name, GROUP[r.group]));
    const top = tickers[0]?.symbol;
    const own = [["Tickers", tickers], [top && `For ${top}`, top ? forTicker(top) : []]];
    const exact = top && [top, top.split(".")[0]].includes(q.toUpperCase());
    const commandFirst = !exact && commands.some(([, items]) => items.some((i) => i.label.toLowerCase().startsWith(q.toLowerCase())));
    return commandFirst ? [...commands, ...own] : [...own, ...commands];
  }

  function open() {
    if (box?.el.open) return;
    const input = el("input", "", { type: "text", placeholder: "Ticker, company, page or action", autocomplete: "off",
      spellcheck: false, enterKeyHint: "go" });
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-label", "Search tickers, pages and actions");
    input.setAttribute("aria-expanded", "true");
    input.setAttribute("aria-controls", "palette-list");
    input.setAttribute("aria-autocomplete", "list");
    const list = el("div", "", { id: "palette-list", className: "palette-list" });
    list.setAttribute("role", "listbox");
    list.setAttribute("aria-label", "Results");
    const status = el("p", "", { className: "muted small" });
    status.setAttribute("role", "status");
    const body = el("div", "", { className: "palette" });
    body.append(input, status, list);

    let options = [], at = 0, found = [], latest = 0, timer, picked = false, mine = null;
    function select(next, scroll = true) {
      options[at]?.node.setAttribute("aria-selected", "false");
      at = options.length ? (next + options.length) % options.length : 0;
      const on = options[at];
      if (!on) return input.removeAttribute("aria-activedescendant");
      on.node.setAttribute("aria-selected", "true");
      input.setAttribute("aria-activedescendant", on.node.id);
      if (scroll) on.node.scrollIntoView({ block: "nearest" });
    }
    function run(item) {
      box.close();
      item.run();
    }
    function draw(keep) {
      const chosen = keep && picked && options[at]?.item.label;  // keep what the user moved to
      options = [];
      list.replaceChildren(...sections(input.value.trim(), found).filter(([heading, items]) => heading && items.length).map(([heading, items]) => {
        const group = el("div");
        group.setAttribute("role", "group");
        group.setAttribute("aria-label", heading);
        const title = el("div", heading, { className: "palette-head" });
        title.setAttribute("aria-hidden", "true");
        group.append(title, ...items.map((item) => {
          const node = el("div", "", { id: `palette-${options.length}`, className: "palette-item" });
          node.setAttribute("role", "option");
          node.setAttribute("aria-selected", "false");
          const text = el("span");
          text.append(el("b", item.label), item.sub ? el("small", item.sub) : "");
          node.append(icon(item.glyph), text, item.tag ? el("em", item.tag) : "");
          const n = options.length;
          node.onmousemove = () => { if (at !== n) { picked = true; select(n, false); } };
          node.onclick = () => run(item);
          options.push({ item, node });
          return node;
        }));
        return group;
      }));
      at = 0;
      const same = chosen ? options.findIndex((o) => o.item.label === chosen) : -1;
      select(Math.max(same, 0), same > 0);
    }

    async function search(q, remote) {
      const id = ++latest;
      try {
        const r = await api(`/search?remote=${remote ? 1 : 0}&q=${encodeURIComponent(q)}`);
        if (id !== latest || !box?.el.open) return;
        found = r.results;
        draw(remote);
        status.textContent = r.yahoo_error ? "Only your lists were searched: Yahoo did not answer."
          : !options.length ? "Nothing found. Check the spelling, or type the full ticker." : "";
      } catch (e) {
        if (id === latest && box?.el.open) status.textContent = e.message;
      }
    }
    input.oninput = () => {
      clearTimeout(timer);
      latest++;
      const q = input.value.trim();
      found = [];
      picked = false;
      status.textContent = "";
      draw();
      if (!q) return;
      search(q, false);
      if (q.length > 1) timer = setTimeout(() => search(q, true), 350);
    };
    input.onkeydown = (e) => {
      const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
      if (step) { e.preventDefault(); picked = true; select(at + step); }
      else if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); if (options[at]) run(options[at].item); }
    };

    const make = matchMedia("(max-width: 760px)").matches ? fullscreen : dialog;
    // The close event arrives a moment after closing, possibly after the palette has been reopened.
    box = mine = make({ title: "Search", body, onClose: () => { clearTimeout(timer); if (box === mine) box = null; } });
    box.el.classList.add("palette-dialog");
    draw();
    input.focus();
  }

  bus.on("palette:open", open);
  addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "k") {
      if (box?.el.open) { e.preventDefault(); box.close(); }
      else if (!document.querySelector("dialog[open]")) { e.preventDefault(); open(); }
    } else if (e.key === "/" && !e.ctrlKey && !e.metaKey && !e.altKey && !e.defaultPrevented && !occupied(e.target)) {
      e.preventDefault();
      open();
    }
  });
}

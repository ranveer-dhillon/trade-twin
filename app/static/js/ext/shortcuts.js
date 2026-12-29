// Keyboard shortcuts: "g" then a letter opens a page, "?" lists them. Never while typing or in a dialog.
import { el } from "../core/dom.js";
import { dialog } from "../core/ui.js";

const GO = [["h", "home", "Home"], ["c", "chart", "Chart"], ["w", "watchlist", "Watchlist"], ["s", "screener", "Scanner"],
  ["p", "plans", "Trade plans"], ["j", "journal", "Journal"], ["a", "alerts", "Alerts"], ["b", "backtest", "Backtest"],
  [",", "settings", "Settings"]];

// Keys belong to the field, menu or dialog that has them.
export const occupied = (target) => !!target.closest?.("input, select, textarea, [contenteditable=true]")
  || !!document.querySelector("dialog[open], .menu");

export function start({ bus, navigate, pages }) {
  const go = GO.filter(([, page]) => pages.has(page));
  let waiting = 0;

  function help() {
    const row = (keys, what, join = " then ") => {
      const dt = el("dt");
      keys.forEach((k, i) => dt.append(i ? join : "", el("kbd", k)));
      return [dt, el("dd", what)];
    };
    const list = (title, rows) => {
      const dl = el("dl", "", { className: "keys" });
      dl.append(...rows.flatMap((entry) => row(...entry)));
      return [el("h3", title), dl];
    };
    dialog({ title: "Keyboard shortcuts", body: [
      ...list("Anywhere", [[["Ctrl or ⌘ + K"], "Search and commands"], [["/"], "Search and commands"], [["?"], "This list"],
        ...go.map(([key, , label]) => [["g", key], label])]),
      ...list("Chart, when the chart has focus", [[["←", "→"], "Move back or forward", " or "], [["+", "−"], "Zoom", " or "], [["Home"], "Reset"]]),
      ...list("Replay", [[["→"], "Next bar"], [["Space"], "Play or pause"]]),
    ] });
  }

  addEventListener("keydown", (e) => {
    if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || e.repeat || occupied(e.target)) { waiting = 0; return; }
    if (e.key === "?") { e.preventDefault(); help(); return; }
    if (e.key === "Shift") return;
    const found = waiting && Date.now() - waiting < 1500 && go.find(([key]) => key === e.key.toLowerCase());
    waiting = 0;
    if (found) { e.preventDefault(); navigate(found[1]); }
    else if (e.key === "g") waiting = Date.now();
  });
  bus.on("shortcuts:help", help);
}

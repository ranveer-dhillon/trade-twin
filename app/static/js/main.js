// The shell: theme, navigation, header rate, router and app-wide extensions.
import { api } from "./core/api.js";
import { bus } from "./core/bus.js";
import { el } from "./core/dom.js";
import { num } from "./core/format.js";
import { EXTENSIONS, PAGES, PANELS, loadModules } from "./core/registry.js";
import { href, navigate, parse, startRouter } from "./core/router.js";
import { button, icon, menu, sheet } from "./core/ui.js";

/* ---------- theme ---------- */
const THEMES = [["system", "System theme", "monitor"], ["light", "Light theme", "sun"], ["dark", "Dark theme", "moon"]];
const savedTheme = () => { const t = localStorage.getItem("theme"); return THEMES.some(([k]) => k === t) ? t : "system"; };
function applyTheme(theme) {
  if (theme === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
}
applyTheme(savedTheme());
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (savedTheme() === "system") bus.emit("theme:changed"); });

const themeButton = menu("Theme", () => THEMES.map(([value, label, glyph]) => ({
  label, icon: glyph, checked: savedTheme() === value,
  onSelect: () => {
    localStorage.setItem("theme", value);
    applyTheme(value);
    themeButton.replaceChildren(icon(glyph));
    bus.emit("theme:changed");
  },
})), { icon: THEMES.find(([k]) => k === savedTheme())[2] });

/* ---------- navigation ---------- */
// Order within each group, and defaults for pages that export no group or icon.
const GROUPS = {
  Market: { home: "home", calendar: "calendar", sectors: "sectors" },
  Research: { chart: "chart", grid: "grid", compare: "compare", watchlist: "list", screener: "scan", research: "search" },
  Trading: { plans: "plan", journal: "journal", backtest: "backtest", replay: "replay" },
  System: { alerts: "bell", settings: "settings", sources: "database", backup: "download" },
};
const MAIN = ["home", "chart", "watchlist", "screener"];

function navItems(pages) {
  const known = Object.entries(GROUPS).flatMap(([group, names]) => Object.entries(names).map(([name, glyph]) => [name, group, glyph]));
  const items = [...pages].filter(([, p]) => p.nav).map(([name, p]) => {
    const at = known.findIndex(([n]) => n === name), [, group, glyph] = known[at] ?? [name, "System", "file"];
    return { name, label: p.nav, group: p.group ?? group, icon: p.icon ?? glyph, at: at < 0 ? known.length : at };
  });
  return items.sort((a, b) => a.at - b.at);
}

function navLink(item, current) {
  const a = el("a", "", { href: href(item.name), className: "navlink" });
  a.append(icon(item.icon), item.label);
  if (item.name === current) a.setAttribute("aria-current", "page");
  return a;
}

function grouped(items, current) {
  return Object.keys(GROUPS).flatMap((group) => {
    const own = items.filter((i) => i.group === group);
    if (!own.length) return [];
    const box = el("div", "", { className: "navgroup" });
    box.append(el("span", group), ...own.map((i) => navLink(i, current)));
    return [box];
  });
}

async function showRate() {
  const node = document.getElementById("fx");
  try {
    const r = await api("/fx/usdcad");
    node.textContent = `USD/CAD ${num(r.value.rate, 4)} · Bank of Canada, ${r.value.date}${r.stale ? " · Stale" : ""}`;
  } catch { node.textContent = "USD/CAD rate unavailable"; }
}

const [pages, panels, extensions] = await Promise.all([
  loadModules("pages", PAGES), loadModules("panels", PANELS), loadModules("ext", EXTENSIONS)]);
const items = navItems(pages), view = document.getElementById("view");
const current = () => { const p = parse(location.hash).page; return pages.has(p) ? p : "home"; };

document.getElementById("nav").append(...grouped(items, current()));

const bottom = document.getElementById("bottomnav");
const main = items.filter((i) => MAIN.includes(i.name)), rest = items.filter((i) => !MAIN.includes(i.name));
bottom.append(...main.map((i) => {
  const a = el("a", "", { href: href(i.name) });
  a.append(icon(i.icon), i.label);
  return a;
}));
const moreButton = el("button", "", { type: "button" });
moreButton.append(icon("more"), "More");
moreButton.setAttribute("aria-haspopup", "dialog");
moreButton.onclick = () => { sheet({ title: "All pages", body: grouped(rest, current()) }); };
if (rest.length) bottom.append(moreButton);

const actions = document.getElementById("top-actions");
if (extensions.has("palette")) actions.append(button("Search", { icon: "search", iconOnly: true, variant: "quiet", onClick: () => bus.emit("palette:open") }));
actions.append(themeButton);

document.querySelector(".skip").onclick = (e) => { e.preventDefault(); view.focus(); };

function mark() {
  const name = current();
  for (const a of bottom.querySelectorAll("a")) a.hash === "#" + name ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
  rest.some((i) => i.name === name) ? moreButton.setAttribute("aria-current", "page") : moreButton.removeAttribute("aria-current");
}

// Mid-use, sign in over the page so that nothing typed is lost.
bus.on("unauthorized", (e) => {
  if (e?.midUse && current() !== "login" && pages.has("login")) pages.get("login").signInAgain();
  else navigate("login");
});
// Sign out is listed only with a password, which is learnt without holding up the first paint.
pages.get("login")?.required.then((yes) => {
  if (!yes) return;
  const item = { name: "login", label: "Sign out", group: "System", icon: "external" };
  rest.push(item);
  [...document.querySelectorAll("#nav .navgroup")].find((g) => g.firstChild.textContent === item.group)?.append(navLink(item, current()));
  if (!moreButton.isConnected) bottom.append(moreButton);
});
for (const [name, ext] of extensions) {
  try { ext.start({ api, bus, navigate, href, pages }); } catch (e) { console.error(name, e); }
}
addEventListener("hashchange", () => { scrollTo(0, 0); mark(); });
startRouter({ pages, view, ctx: { bus, navigate, href, panels, pages } });
mark();
showRate();

// The shell: navigation, header rate, router and app-wide extensions.
import { api } from "./core/api.js";
import { bus } from "./core/bus.js";
import { el } from "./core/dom.js";
import { num } from "./core/format.js";
import { EXTENSIONS, PAGES, PANELS, loadModules } from "./core/registry.js";
import { href, navigate, startRouter } from "./core/router.js";

async function showRate() {
  const node = document.getElementById("fx");
  try {
    const r = await api("/fx/usdcad");
    node.textContent = `USD/CAD ${num(r.value.rate, 4)} · Bank of Canada, ${r.value.date}${r.stale ? " · ⚠ stale" : ""}`;
  } catch { node.textContent = "USD/CAD unavailable"; }
}

const [pages, panels, extensions] = await Promise.all([
  loadModules("pages", PAGES), loadModules("panels", PANELS), loadModules("ext", EXTENSIONS)]);
document.getElementById("nav").append(...[...pages].filter(([, p]) => p.nav)
  .map(([name, p]) => el("a", p.nav, { href: href(name) })));
bus.on("unauthorized", () => navigate("login"));
for (const [name, ext] of extensions) {
  try { ext.start({ api, bus, navigate, href, pages }); } catch (e) { console.error(name, e); }
}
startRouter({ pages, view: document.getElementById("view"), ctx: { bus, navigate, href, panels } });
showRate();

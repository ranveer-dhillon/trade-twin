// What the app is made of. Each name is a module at ../<folder>/<name>.js. Order is navigation order.
export const PAGES = ["home", "calendar", "sectors",
  "chart", "grid", "compare", "watchlist", "screener", "research",
  "plans", "journal", "backtest", "replay",
  "alerts", "settings", "sources", "backup", "login"];
export const PANELS = ["trades", "news", "fundamentals"];  // sections under the chart
export const EXTENSIONS = ["palette", "shortcuts", "notify"];  // app-wide features in ../ext/, started once

// A module that fails to load is left out; the rest of the app still works.
export async function loadModules(folder, names) {
  const loaded = await Promise.all(names.map((name) =>
    import(`../${folder}/${name}.js`).then((m) => [name, m], (e) => { console.error(e); return null; })));
  return new Map(loaded.filter(Boolean));
}

// Hash routes: #page, #page/arg, #page/arg?key=value. Unknown pages show Home.
import { api } from "./api.js";
import { el, loadStyle } from "./dom.js";

const decode = (s) => { try { return decodeURIComponent(s); } catch { return s; } };  // the server rejects nonsense

const ALIAS = { data: "sources" };  // the menu calls that page Data

export function parse(hash) {
  const [path, search = ""] = hash.replace(/^#/, "").split(/\?(.*)/s);
  const [page, ...rest] = path.split("/");
  return { page: ALIAS[page] ?? page, arg: rest.length && rest.join("/") ? decode(rest.join("/")) : null,
    query: Object.fromEntries(new URLSearchParams(search)) };
}

export function href(page, arg, query) {
  const search = new URLSearchParams(Object.entries(query ?? {}).filter(([, v]) => v != null)).toString();
  return `#${page}${arg ? "/" + encodeURIComponent(arg) : ""}${search ? "?" + search : ""}`;
}

export const navigate = (page, arg, query) => { location.hash = href(page, arg, query); };

export function startRouter({ pages, view, ctx }) {
  let leaving = new AbortController(), shown = null;
  async function render() {
    const route = parse(location.hash);
    const name = pages.has(route.page) ? route.page : "home", page = pages.get(name);
    leaving.abort(); leaving = new AbortController();
    const { signal } = leaving;
    try { shown?.unmount?.(); } catch (e) { console.error(e); }
    shown = null;
    const root = el("div", "", { id: "page-" + name });
    view.replaceChildren(root);
    document.querySelectorAll("nav a").forEach((a) => a.hash === "#" + name ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
    document.title = `${page.title} · Swingdesk`;
    try {
      if (page.styles) await loadStyle(`pages/${name}`);
      if (signal.aborted) return;
      shown = page;
      // Reads are cancelled when the user leaves; writes are allowed to finish.
      const get = (path, options = {}) => api(path, (options.method ?? "GET") === "GET" ? { signal, ...options } : options);
      await page.mount(root, { arg: route.arg, query: route.query }, { ...ctx, signal, api: get });
    } catch (e) {
      if (signal.aborted) return;
      console.error(e);
      root.append(el("p", "This page could not be shown. Reload and try again.", { className: "error" }));
    }
  }
  addEventListener("hashchange", render);
  render();
}

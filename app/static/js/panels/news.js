// Headlines and filings for one ticker. All text here comes from outside: textContent only.
import { el } from "../core/dom.js";
import { when } from "../core/format.js";
import { emptyState, errorState, loading, notice, section, segmented } from "../core/ui.js";

export const slot = "below";
export const styles = true;

export function outside(text, url) {
  if (!/^https?:\/\//i.test(url ?? "")) return el("span", text);
  return el("a", text, { href: url, target: "_blank", rel: "noopener noreferrer" });
}

const day = (s) => s && s.length === 10 ? s : when(s);
const row = (title, meta) => {
  const li = el("li");
  li.append(title, el("small", meta.filter(Boolean).join(" · "), { className: "muted" }));
  return li;
};
const list = (items) => { const ul = el("ul", "", { className: "feed" }); ul.append(...items); return ul; };

export const headlineList = (items) =>
  list(items.map((n) => row(outside(n.title, n.url), [n.symbol, n.publisher, n.published_at && day(n.published_at)])));

// Fills box with headlines or filings for a symbol, with its own loading, empty and error states.
export async function fill(box, ctx, kind, symbol, current = () => true) {
  box.replaceChildren(loading(kind === "news" ? "Loading headlines" : "Loading filings", 3));
  let d;
  try { d = await ctx.api(`/${kind}/${encodeURIComponent(symbol)}`, { timeout: 60000 }); }
  catch (e) {
    if (current() && e.message) box.replaceChildren(errorState(e.message, { onRetry: () => fill(box, ctx, kind, symbol, current) }));
    return;
  }
  if (!current()) return;
  const out = [];
  if (d.warning) out.push(notice(d.stale ? `Showing older items. ${d.warning}` : d.warning));
  if (d.reason) out.push(el("p", d.reason, { className: "muted small" }));
  if (d.sedar_url) { const p = el("p", ""); const a = outside("Search SEDAR+", d.sedar_url); a.className = "more"; p.append(a); out.push(p); }
  const items = d.items.map((n) => kind === "news"
    ? row(outside(n.title, n.url), [n.publisher, n.published_at && day(n.published_at)])
    : row(outside(n.title, n.url), [n.form, n.published_at && day(n.published_at)]));
  if (!items.length && kind === "news") out.push(emptyState("No recent headlines were found for this ticker."));
  if (items.length) {
    const shown = 8, ul = list(items.slice(0, shown));
    out.push(ul);
    if (items.length > shown) {
      const more = el("button", `Show ${items.length - shown} more`, { type: "button" });
      more.onclick = () => { ul.append(...items.slice(shown)); more.remove(); };
      out.push(more);
    }
  }
  if (d.fetched_at) out.push(el("p", `Source: ${d.source}, fetched ${when(d.fetched_at)}`, { className: "source" }));
  box.replaceChildren(...out);
}

export function create(box, { ctx }) {
  const body = el("div");
  let symbol = null, kind = "news", run = 0;
  const show = () => { const id = ++run; fill(body, ctx, kind, symbol, () => id === run); };
  const choose = segmented([{ value: "news", label: "Headlines" }, { value: "filings", label: "Filings" }], kind,
    (v) => { kind = v; show(); }, { label: "News or filings" });
  box.append(section("News and filings", { actions: choose }, body));
  return { update({ meta }) { symbol = meta.symbol; show(); } };
}

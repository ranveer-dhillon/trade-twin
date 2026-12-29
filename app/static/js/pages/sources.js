import { el } from "../core/dom.js";
import { when } from "../core/format.js";
import { dataTable, errorState, loading, pageHeader, section } from "../core/ui.js";

export const title = "Data sources";
export const nav = "Data";
export const group = "System";
export const icon = "database";

export async function mount(root, params, ctx) {
  const box = el("div"), planned = el("ul");
  const later = section("Not available yet", {}, planned);
  root.append(pageHeader("Data sources"), box, later);

  async function load() {
    later.hidden = true;
    box.replaceChildren(loading("Loading data sources", 5));
    try {
      const s = await ctx.api("/sources");
      box.replaceChildren(dataTable({
        label: "Data sources", rows: s.sources, key: (x) => x.id,
        columns: [
          { key: "id", label: "Source", cell: (x) => el("b", x.id) },
          { key: "use", label: "Used for", wide: true },
          { key: "last_ok", label: "Last success", cell: (x) => when(x.last_ok), value: (x) => x.last_ok },
          { key: "last_error", label: "Last error", wide: true, value: (x) => x.last_error_at, cell: (x) => x.last_error ? `${when(x.last_error_at)}: ${x.last_error}` : "None" },
          { key: "note", label: "Notes", wide: true }],
      }));
      planned.replaceChildren(...s.planned.map((p) => el("li", `${p.feature}: ${p.when}`)));
      later.hidden = !s.planned.length;
    } catch (e) { if (!ctx.signal.aborted) box.replaceChildren(errorState(e.message, { onRetry: load })); }
  }
  await load();
}

import { build, el, table } from "../core/dom.js";
import { when } from "../core/format.js";

export const title = "Data sources";
export const nav = "Data sources";

const MARKUP = `
<h1>Data sources</h1>
<div id="sources" class="scroll"></div>
<h2>Not available yet</h2>
<ul id="planned"></ul>`;

export async function mount(root, params, ctx) {
  const $ = build(root, MARKUP);
  try {
    const s = await ctx.api("/sources");
    $("sources").replaceChildren(table(["Source", "Used for", "Last success", "Last error", "Notes"],
      s.sources.map((x) => [x.id, x.use, when(x.last_ok), x.last_error ? `${when(x.last_error_at)}: ${x.last_error}` : "none", x.note])));
    $("planned").replaceChildren(...s.planned.map((p) => el("li", `${p.feature}: ${p.when}`)));
  } catch (e) { $("sources").replaceChildren(el("p", e.message, { className: "error" })); }
}

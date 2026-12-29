// A ticker box with name suggestions.
import { el } from "../core/dom.js";
import { button } from "../core/ui.js";

let uid = 0;

export function picker(ctx, { label = "Ticker or company", placeholder = "AAPL, SHOP.TO, ^GSPC", submit = "Load", value = "", onPick }) {
  const id = `picker-${++uid}`;
  const form = el("form", "", { className: "picker" });
  const box = el("input", "", { id, placeholder, value, autocomplete: "off", spellcheck: false, required: true });
  box.setAttribute("list", id + "-list");
  const list = el("datalist", "", { id: id + "-list" });
  form.append(el("label", label, { htmlFor: id, className: "sr" }), box, list, button(submit, { type: "submit" }));
  form.input = box;
  form.onsubmit = (e) => { e.preventDefault(); if (box.value.trim()) onPick(box.value.trim()); };
  let timer;
  box.oninput = (e) => {
    if (e.inputType === undefined || e.inputType === "insertReplacementText") return;  // picked from the list
    clearTimeout(timer);
    const q = box.value.trim();
    if (q.length < 2) return;
    timer = setTimeout(async () => {
      try { list.replaceChildren(...(await ctx.api("/search?q=" + encodeURIComponent(q))).results.map((r) => el("option", r.name, { value: r.symbol }))); }
      catch { list.replaceChildren(); }  // typing a ticker still works
    }, 250);
  };
  return form;
}

// DOM helpers. Remote text goes in through textContent only, never as HTML.
import { href } from "./router.js";

export const el = (tag, text, props = {}) => Object.assign(document.createElement(tag), { textContent: text ?? "" }, props);
export const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

// For a page's own fixed markup. Never put data into the string. Returns a lookup by id within root.
export function build(root, markup) {
  root.innerHTML = markup;
  return (id) => root.querySelector("#" + id);
}

export function say(node, text, error = false) { node.textContent = text; node.classList.toggle("error", error); }

export function table(headers, rows, numeric = false) {
  const t = el("table"); if (numeric) t.className = "num";
  const head = t.createTHead().insertRow();
  headers.forEach((h) => head.append(el("th", h, { scope: "col" })));
  const body = t.createTBody();
  rows.forEach((cells) => { const tr = body.insertRow(); cells.forEach((c) => { const td = tr.insertCell(); c instanceof Node ? td.append(c) : td.textContent = c; }); });
  return t;
}

export const link = (text, to) => el("a", text, { href: to });
export const tickerLink = (symbol) => link(symbol, href("chart", symbol));

const styles = new Map();
export function loadStyle(path) {
  if (!styles.has(path)) styles.set(path, new Promise((done) => {
    const node = el("link", "", { rel: "stylesheet", href: `/static/css/${path}.css` });
    node.onload = node.onerror = done;
    document.head.append(node);
  }));
  return styles.get(path);
}

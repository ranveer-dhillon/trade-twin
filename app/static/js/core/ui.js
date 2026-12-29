// Shared components. Each returns a DOM node; text only ever goes in through textContent.
// Signatures and examples: docs/DESIGN.md.
import { bus } from "./bus.js";
import { css, el } from "./dom.js";
import { num, when } from "./format.js";

const SVG = "http://www.w3.org/2000/svg";
const ICONS = {
  home: "M2 7.5 8 2.5l6 5M3.5 6.5V13.5h9V6.5M6.5 13.5v-4h3v4",
  calendar: "M2.5 3.5h11v10h-11zM2.5 6.5h11M5.5 1.5v3M10.5 1.5v3",
  sectors: "M2.5 2.5h11v11h-11zM8.5 2.5v11M8.5 8h5M2.5 9.5h6",
  chart: "M4.5 3v2M4.5 11v2M3 5h3v6H3zM11.5 1.5v3M11.5 10v3M10 4.5h3V10h-3z",
  grid: "M2.5 2.5h4.5v4.5H2.5zM9 2.5h4.5v4.5H9zM2.5 9h4.5v4.5H2.5zM9 9h4.5v4.5H9z",
  compare: "M2 12 6 7l3 2.5L14 4M2 6l4 4 3-4 5 5",
  list: "M5.5 4h8M5.5 8h8M5.5 12h8M2.5 4h.01M2.5 8h.01M2.5 12h.01",
  scan: "M2 3h12L9.500 8.500V13L6.500 11.500V8.500z",
  search: "M7 2.500a4.500 4.500 0 1 0 0 9 4.500 4.500 0 0 0 0-9M10.500 10.500 14 14",
  file: "M3.500 1.500h6l3 3v10h-9zM9.500 1.500v3h3M5.500 8h5M5.500 11h5",
  plan: "M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2M8 5.500a2.500 2.500 0 1 0 0 5 2.500 2.500 0 0 0 0-5",
  journal: "M3.500 2h9v12h-9zM6 2v12M8.500 5h2",
  backtest: "M2.500 8a5.500 5.500 0 1 0 1.700-4M2.500 1.500V4.500h3M8 5v3.500l2 1",
  replay: "M4.500 3v10l8-5z",
  bell: "M4 11V7a4 4 0 0 1 8 0v4l1.500 1.500h-11zM6.500 14.500h3",
  settings: "M2 4.500h6M11 4.500h3M9.500 3v3M2 11.500h3M8 11.500h6M6.500 10v3",
  database: "M3 4c0-1.100 2.200-2 5-2s5 .900 5 2-2.200 2-5 2-5-.900-5-2M3 4v8c0 1.100 2.200 2 5 2s5-.900 5-2V4M3 8c0 1.100 2.200 2 5 2s5-.900 5-2",
  download: "M8 2v8M4.500 7 8 10.500 11.500 7M2.500 13.500h11",
  more: "M3.500 8h.01M8 8h.01M12.500 8h.01",
  dots: "M8 3.500h.01M8 8h.01M8 12.500h.01",
  x: "M4 4l8 8M12 4l-8 8",
  check: "M3 8.500 6.500 12 13 4.500",
  clock: "M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2M8 4.500V8l2.500 1.500",
  alert: "M8 2 14.500 13.500h-13zM8 6.500v3M8 11.500h.01",
  info: "M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2M8 7.500V11M8 5h.01",
  up: "M8 13V3M4 7l4-4 4 4",
  down: "M8 3v10M4 9l4 4 4-4",
  flat: "M3 8h10",
  external: "M9 2.500h4.500V7M13.500 2.500 7.500 8.500M11.500 9.500v4h-9v-9h4",
  plus: "M8 3v10M3 8h10",
  trash: "M3 4.500h10M6 4.500v-2h4v2M4.500 4.500l.500 9h6l.500-9",
  star: "M8 2l1.800 3.800 4.200.500-3.100 2.900.800 4.100L8 11.200l-3.700 2.100.800-4.100L2 6.300l4.200-.500z",
  sun: "M8 5a3 3 0 1 0 0 6 3 3 0 0 0 0-6M8 1v1.500M8 13.500V15M1 8h1.500M13.500 8H15M3 3l1 1M12 12l1 1M13 3l-1 1M4 12l-1 1",
  moon: "M13.500 9.500A5.500 5.500 0 0 1 6.500 2.500a5.500 5.500 0 1 0 7 7",
  monitor: "M2 2.500h12v8.500H2zM5.500 14h5M8 11v3",
  chevron: "M4 6l4 4 4-4",
  expand: "M2.500 6V2.500H6M10 2.500h3.500V6M13.500 10v3.500H10M6 13.500H2.500V10",
};

export function icon(name, className = "") {
  const svg = document.createElementNS(SVG, "svg"), path = document.createElementNS(SVG, "path");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("class", `icon ${className}`.trim());
  svg.setAttribute("aria-hidden", "true");
  path.setAttribute("d", ICONS[name] ?? ICONS.info);
  svg.append(path);
  return svg;
}

const node = (tag, className, ...children) => {
  const n = el(tag, "", className ? { className } : {});
  n.append(...children.filter((c) => c != null && c !== false && c !== ""));
  return n;
};
let uid = 0;
const nextId = () => `ui-${++uid}`;

/* ---------- controls ---------- */

export function button(label, { variant = "default", icon: glyph, iconOnly = false, onClick, type = "button", href, pressed, disabled = false, className = "" } = {}) {
  const b = el(href ? "a" : "button", "");
  if (href) b.href = href; else { b.type = type; b.disabled = disabled; }
  b.className = [href ? "btn" : "", variant === "default" ? "" : "btn-" + variant, iconOnly ? "btn-icon" : "", className].filter(Boolean).join(" ");
  if (glyph) b.append(icon(glyph));
  if (iconOnly) { b.setAttribute("aria-label", label); b.title = label; } else b.append(label);
  if (pressed != null) b.setAttribute("aria-pressed", pressed);
  if (onClick) b.onclick = onClick;
  return b;
}

export const input = (props = {}) => el("input", "", props);

export function select(options, value, props = {}) {
  const s = el("select", "", props);
  s.append(...options.map((o) => typeof o === "string" ? el("option", o, { value: o }) : el("option", o.label, { value: o.value })));
  if (value != null) s.value = value;
  return s;
}

export function check(label, props = {}) {
  return node("label", "check", el("input", "", { ...props, type: "checkbox" }), label);
}

export function field(label, control, { hint, error, hideLabel = false, className = "" } = {}) {
  control.id ||= nextId();
  const note = hint ? el("span", hint, { className: "field-hint", id: nextId() }) : null;
  const problem = el("span", "", { className: "field-error", id: nextId(), hidden: true });
  const box = node("div", `field ${className}`.trim(), el("label", label, { htmlFor: control.id, className: hideLabel ? "sr" : "" }), control, note, problem);
  box.setError = (message) => {
    problem.hidden = !message;
    problem.replaceChildren(...(message ? [icon("alert"), message] : []));
    control.setAttribute("aria-invalid", !!message);
    control.setAttribute("aria-describedby", [note?.id, message && problem.id].filter(Boolean).join(" "));
  };
  box.setError(error);
  return box;
}

export function segmented(options, value, onChange, { label } = {}) {
  const box = node("div", "seg");
  box.setAttribute("role", "group");
  if (label) box.setAttribute("aria-label", label);
  const items = options.map((o) => typeof o === "string" ? { value: o, label: o } : o);
  box.set = (v) => { box.value = v; [...box.children].forEach((b, i) => b.setAttribute("aria-pressed", items[i].value === v)); };
  box.append(...items.map((o) => button(o.label, { onClick: () => { box.set(o.value); onChange?.(o.value); } })));
  box.set(value);
  return box;
}

export function tabs(items, value, onChange, { label } = {}) {
  const box = node("div", "tabs");
  box.setAttribute("role", "tablist");
  if (label) box.setAttribute("aria-label", label);
  box.set = (v) => {
    box.value = v;
    [...box.children].forEach((b) => { const on = b.dataset.value === String(v); b.setAttribute("aria-selected", on); b.tabIndex = on ? 0 : -1; });
    box.querySelector("[aria-selected=true]")?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  };
  const choose = (v) => { box.set(v); onChange?.(v); };
  box.append(...items.map((t) => {
    const b = button(t.label, { onClick: () => choose(t.value) });
    b.setAttribute("role", "tab");
    b.dataset.value = t.value;
    return b;
  }));
  box.onkeydown = (e) => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!step) return;
    const list = [...box.children], next = list[(list.indexOf(document.activeElement) + step + list.length) % list.length];
    next.focus(); next.click();
  };
  box.set(value);
  return box;
}

export const toolbar = (...children) => node("div", "toolbar", ...children);

export function chip(text, { onRemove, onClick, pressed } = {}) {
  if (onClick) return button(text, { onClick, pressed, className: "chip" });
  const c = node("span", "chip", text);
  if (onRemove) c.append(button(`Remove ${text}`, { icon: "x", iconOnly: true, onClick: onRemove }));
  return c;
}

/* ---------- data display ---------- */

const STATUS = { current: ["check", "Current"], delayed: ["clock", "Delayed"], stale: ["alert", "Stale"] };
export function statusBadge(status, text) {
  const [glyph, word] = STATUS[status] ?? ["info", status ?? "Unknown"];
  const b = node("span", "badge", icon(glyph), text ?? word);
  b.dataset.status = status;
  return b;
}

// Market direction. The only place green and red appear, always with an arrow and a sign.
export function change(value, { digits = 2, suffix = "%", missing = "N/A" } = {}) {
  if (value == null) return el("span", missing, { className: "muted" });
  const shownValue = Number(value.toFixed(digits)) || 0;  // -0.02 at one decimal is flat, not a fall
  const way = shownValue > 0 ? "up" : shownValue < 0 ? "down" : "flat";
  return node("span", `change ${way === "flat" ? "muted" : way}`, icon(way), `${shownValue > 0 ? "+" : ""}${num(shownValue, digits)}${suffix}`);
}

export function sourceLine({ source, fetched_at, status, detail } = {}) {
  return node("p", "source", status && statusBadge(status),
    el("span", [source && `Source: ${source}`, detail, fetched_at && `fetched ${when(fetched_at)}`].filter(Boolean).join(" · ")));
}

// items: [{label, value, change?, sub?, href?}]. value and sub take text or nodes.
export function statStrip(items) {
  return node("div", "stats", ...items.map(stat));
}
export function stat({ label, value, change: delta, sub, href }) {
  const box = node(href ? "a" : "div", "stat", el("span", label),
    node("b", "", value ?? "N/A", delta !== undefined && change(delta)), sub && node("small", "", sub));
  if (href) box.href = href;
  return box;
}

const titleRow = (title, sub, actions, tag) => [el(tag, title), sub && el("span", sub, { className: "muted small" }),
  actions && node("div", "end", ...[actions].flat())];
export const pageHeader = (title, { sub, actions } = {}) => node("header", "page-head", ...titleRow(title, sub, actions, "h1"));
export function section(title, { sub, actions, id } = {}, ...children) {
  const s = node("section", "section", node("div", "section-head", ...titleRow(title, sub, actions, "h2")), ...children);
  const h = s.querySelector("h2");
  h.id = id ?? nextId();
  s.setAttribute("aria-labelledby", h.id);
  return s;
}

/* ---------- states ---------- */

export function loading(label = "Loading", lines = 3) {
  const box = node("div", "skeleton", el("span", label, { className: "sr" }), ...Array.from({ length: lines }, () => el("i", "")));
  box.setAttribute("role", "status");
  return box;
}
export const skeleton = () => node("span", "skel", el("span", "Loading", { className: "sr" }));

export function emptyState(text, { title, action } = {}) {
  return node("div", "state", title && el("b", title), el("p", text), action);
}

export function errorState(message, { onRetry, title = "Could not load" } = {}) {
  const box = node("div", "state error", node("b", "", icon("alert"), title), el("p", message),
    onRetry && button("Try again", { onClick: onRetry }));
  box.setAttribute("role", "alert");
  return box;
}

export function notice(text, { tone = "warn" } = {}) {
  const box = node("p", `notice ${tone}`, icon(tone === "info" ? "info" : "alert"), el("span", text));
  box.setAttribute("role", tone === "error" ? "alert" : "note");
  return box;
}

export function progressBar(label = "Progress") {
  const bar = el("progress", "", { max: 1, value: 0 }), text = el("span", "");
  bar.setAttribute("aria-label", label);
  const box = node("div", "progress", bar, text);
  box.set = (done, total, message) => {
    bar.max = total || 1; bar.value = done;
    text.textContent = message ?? `${done} of ${total}`;
  };
  return box;
}

/* ---------- overlays ---------- */

function modal(kind, { title, body, actions = [], onClose }) {
  const id = nextId(), back = document.activeElement;
  const d = node("dialog", kind);
  const close = () => d.close();
  const content = node("div", "dialog-body", ...[body].flat());
  d.append(node("div", "dialog-head", el("h2", title, { id }), button("Close", { icon: "x", iconOnly: true, variant: "quiet", onClick: close })), content);
  if (actions.length) d.append(node("div", "dialog-foot", ...actions.map((a) => button(a.label, {
    variant: a.variant, onClick: async () => { if (await a.onSelect?.() !== false) close(); },
  }))));
  d.setAttribute("aria-labelledby", id);
  const gone = () => close();
  d.addEventListener("close", () => {
    removeEventListener("hashchange", gone);
    d.remove(); onClose?.();
    if (back?.isConnected) back.focus();
  });
  // A click on the backdrop or on a link closes it.
  d.addEventListener("click", (e) => { if ((e.target === d && kind !== "full") || e.target.closest("a[href^='#']")) close(); });
  addEventListener("hashchange", gone);
  document.body.append(d);
  d.showModal();
  return { el: d, body: content, close };
}
export const dialog = (options) => modal("", options);
export const sheet = (options) => modal("sheet", options);
export const fullscreen = (options) => modal("full", options);

export const confirmDialog = (message, { label = "Delete", title = "Please confirm" } = {}) => new Promise((done) => {
  let answer = false;
  dialog({ title, body: el("p", message), onClose: () => done(answer), actions: [
    { label: "Cancel" }, { label, variant: "danger", onSelect: () => { answer = true; } }] });
});

// A button that asks again in place before doing something that cannot be undone.
export function inlineConfirm(label, onConfirm, { question = `${label}?`, ariaLabel, icon: glyph = "trash" } = {}) {
  const box = node("span", "confirm");
  const ask = button(label, { variant: "quiet", icon: glyph, onClick: () => {
    const yes = button(label, { variant: "danger", onClick: async () => { yes.disabled = true; await onConfirm(); reset(); } });
    box.replaceChildren(el("span", question), yes, button("Cancel", { onClick: () => { reset(); ask.focus(); } }));
    yes.focus();
  } });
  if (ariaLabel) ask.setAttribute("aria-label", ariaLabel);
  const reset = () => box.replaceChildren(ask);
  reset();
  return box;
}

const narrow = matchMedia("(max-width: 760px)");

// items: [{label, onSelect?, href?, icon?, confirm?, checked?}]. A popup on wide screens, a sheet on narrow ones.
export function menu(label, items, { icon: glyph = "dots", iconOnly = true, variant = "quiet" } = {}) {
  const trigger = button(label, { icon: glyph, iconOnly, variant });
  trigger.setAttribute("aria-haspopup", "menu");
  trigger.onclick = () => {
    const list = node("div", "menu-list");
    list.setAttribute("role", "menu");
    let close;
    list.append(...[typeof items === "function" ? items() : items].flat().map((item) => {
      const b = button(item.label, { icon: item.icon, href: item.href, onClick: async () => {
        close();
        if (item.confirm && !await confirmDialog(item.confirm, { label: item.label })) return;
        item.onSelect?.();
      } });
      b.setAttribute("role", item.checked == null ? "menuitem" : "menuitemradio");
      if (item.checked != null) b.setAttribute("aria-checked", item.checked);
      return b;
    }));
    list.onkeydown = (e) => {
      const all = [...list.children], at = all.indexOf(document.activeElement);
      const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: all.length - 1 }[e.key];
      if (to == null) return;
      e.preventDefault();
      all[(to + all.length) % all.length].focus();
    };
    if (narrow.matches) {
      ({ close } = sheet({ title: label, body: list }));
    } else {
      const pop = node("div", "menu", list);
      pop.popover = "auto";
      (trigger.closest("dialog") ?? document.body).append(pop);
      pop.showPopover();
      const at = trigger.getBoundingClientRect(), size = pop.getBoundingClientRect();
      pop.style.left = `${Math.max(8, Math.min(at.right - size.width, innerWidth - size.width - 8))}px`;
      pop.style.top = `${at.bottom + size.height + 8 > innerHeight ? Math.max(8, at.top - size.height - 4) : at.bottom + 4}px`;
      close = () => { if (pop.isConnected) { pop.hidePopover(); trigger.focus(); } };
      pop.addEventListener("toggle", (e) => { if (e.newState === "closed") pop.remove(); });
    }
    list.firstElementChild?.focus();
  };
  return trigger;
}

let toasts;
// An error belongs to the page it happened on.
addEventListener("hashchange", () => toasts?.querySelectorAll(".toast.error").forEach((t) => t.remove()));
export function toast(message, { tone = "info", action, seconds = tone === "error" ? 10 : 5 } = {}) {
  if (!toasts?.isConnected) {
    toasts = node("div", "toasts");
    toasts.setAttribute("aria-live", "polite");
    document.body.append(toasts);
  }
  const close = () => t.remove();
  const t = node("div", `toast ${tone}`, el("span", message),
    action && button(action.label, { onClick: () => { close(); action.onSelect(); } }),
    button("Dismiss", { icon: "x", iconOnly: true, variant: "quiet", onClick: close }));
  toasts.append(t);
  setTimeout(close, seconds * 1000);
  return { close };
}

/* ---------- data table ---------- */

const compare = (a, b) => typeof a === "string" ? a.localeCompare(b) : a - b;

/* columns: [{key, label, cell?(row), value?(row), numeric?, priority?: 1|2|3, sortable?, wide?}]
   The first column is the row's title. Priority 1 stays on the first line of the narrow list, 2 goes
   on the second line with its label, 3 is left out there (and hidden first when space runs short). */
export function dataTable({ columns, rows = [], key = (r) => r.id ?? r.symbol, href, actions, label, empty = "Nothing to show.",
  sort = null, onSort, pageSize = 100, rowClass }) {
  const box = node("div", "dt"), table = el("table"), head = table.createTHead().insertRow(), body = el("tbody");
  table.append(body);
  if (label) table.setAttribute("aria-label", label);
  let data = rows, state = sort, shown = pageSize, width = -1;
  const cols = columns.map((c, i) => ({ priority: i ? 2 : 1, sortable: i === 0 || c.value != null || c.cell == null, ...c }));
  const valueOf = (c, row) => c.value ? c.value(row) : row[c.key];

  const sortBy = (column, dir) => {
    state = column ? { key: column.key, dir: dir ?? (state?.key === column.key ? -state.dir : column.numeric ? -1 : 1) } : null;
    onSort?.(state);
    draw();
  };
  const heads = cols.map((c) => {
    const th = el("th", "", { scope: "col", className: c.numeric ? "n" : "" });
    th.dataset.priority = c.priority;
    if (c.sortable) th.append(button(c.label, { onClick: () => sortBy(c) })); else th.textContent = c.label;
    head.append(th);
    return th;
  });
  if (actions) head.append(node("th", "", el("span", "Actions", { className: "sr" })));

  // The header is hidden in list form, so sorting moves to a menu.
  const sortable = cols.filter((c) => c.sortable);
  const chooser = select([{ value: "", label: "Default" }, ...sortable.map((c) => ({ value: c.key, label: c.label }))], state?.key ?? "");
  const flip = button("Reverse order", { icon: "down", iconOnly: true, onClick: () => state && sortBy(cols.find((c) => c.key === state.key)) });
  chooser.onchange = () => sortBy(cols.find((c) => c.key === chooser.value), cols.find((c) => c.key === chooser.value)?.numeric ? -1 : 1);
  const sortRow = node("div", "dt-sort", field("Sort", chooser), flip);
  const more = button("", { className: "dt-more", onClick: () => { shown += pageSize; draw(); } });
  const none = node("div", "", emptyState(empty));

  function ordered() {
    const c = state && cols.find((x) => x.key === state.key);
    if (!c) return data;
    return [...data].sort((a, b) => {
      const x = valueOf(c, a), y = valueOf(c, b);
      return (x == null) - (y == null) || (x == null ? 0 : compare(x, y) * state.dir);
    });
  }

  function draw() {
    // Remember where the keyboard was, so redrawing does not drop focus to the page.
    const focused = body.contains(document.activeElement) ? document.activeElement : null;
    const row = focused?.closest("tr"), at = row && { key: row.dataset.key, row: row.sectionRowIndex, n: [...row.querySelectorAll("a,button,input")].indexOf(focused) };
    const list = ordered();
    body.replaceChildren(...list.slice(0, shown).map((r) => {
      const tr = el("tr");
      tr.dataset.key = key(r);
      if (rowClass?.(r)) tr.className = rowClass(r);
      cols.forEach((c, i) => {
        const td = tr.insertCell();
        td.className = [i ? "p" + c.priority : "title", c.numeric ? "n" : "", c.wide ? "wide" : ""].join(" ").trim();
        td.dataset.label = c.label;
        td.dataset.priority = c.priority;
        const content = [c.cell ? c.cell(r) : r[c.key] ?? "N/A"].flat();
        const to = i === 0 && href?.(r);
        if (to) td.append(node("a", "row-link", ...content), ""), td.firstChild.href = to;
        else td.append(...content);
      });
      if (actions) {
        const items = actions(r), td = tr.insertCell();
        td.className = "act";
        if (items?.length) td.append(menu(`Actions for ${key(r)}`, items));
      }
      return tr;
    }));
    heads.forEach((th, i) => {
      const on = state?.key === cols[i].key;
      if (on) th.setAttribute("aria-sort", state.dir < 0 ? "descending" : "ascending"); else th.removeAttribute("aria-sort");
      const b = th.firstElementChild;
      if (b) b.replaceChildren(cols[i].label, ...(on ? [icon(state.dir < 0 ? "down" : "up")] : []));
    });
    chooser.value = state?.key ?? "";
    flip.replaceChildren(icon(state?.dir > 0 ? "up" : "down"));
    flip.hidden = !state;
    sortRow.hidden = data.length < 5 || !sortable.length;
    table.hidden = !data.length;
    none.hidden = !!data.length;
    more.hidden = list.length <= shown;
    more.textContent = `Show ${Math.min(pageSize, list.length - shown)} more of ${list.length}`;
    fit();
    if (at) {
      const next = [...body.rows].find((tr) => tr.dataset.key === at.key) ?? body.rows[Math.min(at.row, body.rows.length - 1)];
      const targets = next?.querySelectorAll("a,button,input");
      targets?.[Math.min(at.n, targets.length - 1)]?.focus({ preventScroll: true });
    }
  }

  // Full table if it fits; else drop priority 3; else the list.
  function fit() {
    const room = box.clientWidth;
    if (!room) return;
    box.classList.remove("compact");
    const hide = (p) => table.querySelectorAll("[data-priority]").forEach((c) => c.hidden = c.dataset.priority === "3" && p);
    hide(false);
    if (table.offsetWidth > room) hide(true);
    const list = room < 500 || table.offsetWidth > room;
    if (list) hide(false);
    box.classList.toggle("compact", list);
  }
  new ResizeObserver(() => { if (box.clientWidth !== width) { width = box.clientWidth; fit(); } }).observe(box);

  box.append(sortRow, table, none, more);
  box.setRows = (next) => { data = next; draw(); };
  draw();
  return box;
}

/* ---------- charts ---------- */

// Options every Lightweight Charts instance uses. Call again after theme:changed.
export function chartTheme() {
  const touch = matchMedia("(pointer: coarse)").matches;
  const cross = { color: css("--crosshair"), labelBackgroundColor: css("--surface-2") };
  return {
    autoSize: true,
    layout: { background: { color: css("--surface") }, textColor: css("--muted"), fontFamily: css("--font"),
      attributionLogo: false,  // the shell footer carries the TradingView credit
      panes: { separatorColor: css("--line"), enableResize: !touch } },
    grid: { vertLines: { visible: false }, horzLines: { color: css("--grid") } },
    rightPriceScale: { borderVisible: false }, timeScale: { borderVisible: false },
    crosshair: { mode: 0, vertLine: cross, horzLine: cross },
    handleScroll: { vertTouchDrag: false },  // a vertical swipe scrolls the page, not the chart
  };
}

/* series: [{name, data: [{time, value}], color: "--cmp-1", type?: "line"|"area"|"histogram"}] */
export function lineChart(series, { height = 240, format, label = "Chart" } = {}) {
  const LC = window.LightweightCharts;
  const key = node("div", "chart-key"), holder = node("div", "chart-box"), box = node("div", "chart", key, holder);
  holder.style.height = height + "px";
  holder.setAttribute("role", "img");
  holder.setAttribute("aria-label", label);
  let chart = null, current = series;
  function draw() {
    chart?.remove(); chart = null;
    if (!holder.isConnected) return;
    const theme = chartTheme();
    if (matchMedia("(pointer: coarse)").matches) theme.handleScale = { mouseWheel: false };
    chart = LC.createChart(holder, format ? { ...theme, localization: { priceFormatter: format } } : theme);
    for (const s of current) {
      const color = css(s.color ?? "--cmp-1");
      const type = { area: LC.AreaSeries, histogram: LC.HistogramSeries }[s.type] ?? LC.LineSeries;
      chart.addSeries(type, { color, lineColor: color, lineWidth: 2, topColor: color + "40", bottomColor: color + "08", priceLineVisible: false }).setData(s.data);
    }
    chart.timeScale().fitContent();
    key.replaceChildren(...(current.length < 2 ? [] : current.map((s) => {
      const swatch = el("i"); swatch.style.background = css(s.color ?? "--cmp-1");
      return node("span", "", swatch, s.name);
    })));
  }
  const off = bus.on("theme:changed", draw);
  requestAnimationFrame(draw);
  box.setSeries = (next) => { current = next; draw(); };
  box.remove = () => { off(); chart?.remove(); chart = null; Element.prototype.remove.call(box); };
  Object.defineProperty(box, "chart", { get: () => chart });
  return box;
}

export function sparkline(values, { width = 80, height = 24, label } = {}) {
  const points = values.filter((v) => v != null);
  if (points.length < 2) return el("span", "N/A", { className: "muted" });
  const min = Math.min(...points), span = Math.max(...points) - min || 1;
  const way = points.at(-1) > points[0] ? "up" : points.at(-1) < points[0] ? "down" : "muted";
  const svg = document.createElementNS(SVG, "svg"), line = document.createElementNS(SVG, "polyline");
  for (const [k, v] of Object.entries({ width, height, viewBox: `0 0 ${width} ${height}`, class: `spark ${way}`, role: "img",
    "aria-label": label ?? `Trend, ${way === "muted" ? "flat" : way} over ${points.length} points` })) svg.setAttribute(k, v);
  line.setAttribute("points", points.map((v, i) => `${(i / (points.length - 1) * width).toFixed(1)},${(height - 2 - (v - min) / span * (height - 4)).toFixed(1)}`).join(" "));
  svg.append(line);
  return svg;
}

/* cells: [{label, value, sub?, href?, onSelect?}]. `max` is the value that gets the strongest step. */
export function heatmap(cells, { max, suffix = "%", digits = 2 } = {}) {
  const top = max ?? Math.max(...cells.map((c) => Math.abs(c.value ?? 0)), 1e-9);
  return node("div", "heat", ...cells.map((c) => {
    const step = c.value ? Math.sign(c.value) * Math.min(3, Math.ceil(Math.abs(c.value) / top * 3)) : 0;
    const text = c.value == null ? "N/A" : `${c.value > 0 ? "+" : ""}${num(c.value, digits)}${suffix}`;
    const cell = node(c.href ? "a" : c.onSelect ? "button" : "div", "", el("span", c.label), el("b", text), c.sub && el("small", c.sub));
    cell.dataset.step = step;
    if (c.href) cell.href = c.href;
    if (c.onSelect) { cell.type = "button"; cell.onclick = c.onSelect; }
    return cell;
  }));
}


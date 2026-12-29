# Design reference

For anyone building a page. Use these components; do not add shared CSS. Page-only layout goes in
`css/pages/<name>.css` (export `styles = true`), using tokens only, never raw colours or pixel sizes for type.

## Rules

- Calm, dense, a working tool. No gradients, blur, glows, emoji, oversized text, or grids of identical rounded cards.
- One accent (`--accent`): links, primary button, selection, focus.
- Green and red mean market direction only (price, P/L, returns), always with a sign or arrow: use `change()`,
  never `.up`/`.down` on anything else. Success, warnings, errors and delete are **not** coloured: they use
  neutral surfaces, a heavier border, an icon and words (`notice`, `errorState`, `statusBadge`, `btn-danger`).
- Figures are tabular (set on `body`). Right-align numeric columns (`numeric: true`).
- One scroller: the page. No inner vertical scroll boxes, no sideways scrolling.

## Tokens (`css/tokens.css`)

| Kind | Tokens |
|---|---|
| Surfaces, text | `--bg --surface --surface-2 --text --muted` |
| Lines | `--line` (dividers, decorative), `--border` (controls, 3:1) |
| Accent | `--accent --accent-text --accent-soft` |
| Direction | `--up --down` (text), `--candle-up --candle-down` |
| Charts | `--ma-1..3`, `--cmp-1..6` (in this order), `--equity --benchmark`, `--vol --grid --crosshair` |
| Heatmap | `--heat-d3 -d2 -d1 -0 -u1 -u2 -u3` (diverging), `--seq-1..5` (magnitude, not direction) |
| Space (4px base) | `--s1` 4, `--s2` 8, `--s3` 12, `--s4` 16, `--s5` 24, `--s6` 32, `--s7` 48 |
| Type | `--fs-xs 11, --fs-s 12, --fs 13, --fs-m 14, --fs-l 16, --fs-xl 18` |
| Size | `--control-h` (32; 44 narrow or touch), `--input-size` (16 on touch), `--radius 5`, `--radius-s 3` |
| Layers | `--z-sticky --z-top --z-nav --z-menu --z-toast` |

`--cmp-*` passes the dataviz validator for both surfaces on adjacent pairs (not every pair), so always show
a key or direct labels with them. `--ma-*` are the first three.

Theme: follows the system; the shell's menu sets `data-theme` on `<html>`, stored in `localStorage.theme`.
`theme:changed` fires on either change. Anything that reads colours into a canvas must redraw then
(`lineChart` does it itself; for your own chart use `ctx.bus.on("theme:changed", draw)` and unsubscribe in `unmount`).

## Layout

- Wide (over 760px): left rail, top bar (`#global-search` slot), content up to 1360px.
- Narrow (760px and under): top bar, bottom navigation (Home, Chart, Watchlist, Scanner, More).
- The shell lists only registered pages. A page sets its place with `export const group`
  (`Market | Research | Trading | System`) and `export const icon` (name from the icon list); `nav = null` hides it.
- Two columns: `<div class="cols">` (wraps below 440px each). Framed block: `.panel`. Spacing between blocks: `section()`.
- Check at 390px: every control at least 44px (components already are), no horizontal scroll. Inline links inside a
  sentence are exempt; a link on its own line gets `class="more"`.
- The footer carries the required TradingView credit, so charts set `attributionLogo: false` (`chartTheme` does).

## Components (`js/core/ui.js`)

All return a DOM node. Text is set with `textContent`. `icon` names: home calendar sectors chart grid compare
list scan search file plan journal backtest replay bell settings database download more dots x check clock
alert info up down flat external plus trash star sun moon monitor chevron expand.

| Signature | Example |
|---|---|
| `icon(name, class?)` | `icon("bell")` |
| `button(label, {variant: "default"\|"primary"\|"quiet"\|"danger", icon, iconOnly, onClick, href, type, pressed, disabled})` | `button("New plan", {variant: "primary", icon: "plus", onClick: open})` |
| `input(props)`, `select(options, value, props)`, `check(label, props)` | `select(["1d", "1w"], "1d", {name: "tf"})` |
| `field(label, control, {hint, error, hideLabel})`, then `.setError(text\|"")` | `const f = field("Stop", input({type: "number"})); f.setError("Stop must be below entry.")` |
| `segmented(options, value, onChange, {label})`, `.set(v)` | `segmented(["3M", "6M"], "6M", setRange, {label: "Range"})` |
| `tabs([{value, label}], value, onChange, {label})`, `.set(v)` | `tabs(symbols.map(s => ({value: s, label: s})), "AAPL", load)` |
| `toolbar(...nodes)` | `toolbar(field(...), button("Run"))`; `.grow` marks the stretching item |
| `chip(text, {onRemove, onClick, pressed})` | `chip("AAPL", {onRemove: drop})` |
| `statusBadge(current\|delayed\|stale, text?)` | `statusBadge(row.status)` |
| `change(value, {digits, suffix, missing})` | `change(row.change_1d)` |
| `sourceLine({source, detail, fetched_at, status})` | `sourceLine({source: "Bank of Canada", fetched_at, status})` |
| `pageHeader(title, {sub, actions})` | `root.append(pageHeader("Plans", {actions: button("New")}))` |
| `section(title, {sub, actions, id}, ...children)` | `section("Open positions", {}, table)` |
| `statStrip([{label, value, change, sub, href}])`, `stat(item)` | `statStrip([{label: "Heat", value: "2.1%"}])` |
| `dataTable(options)`, `.setRows(rows)` | below |
| `loading(label, lines)`, `skeleton()` | `box.replaceChildren(loading("Loading plans"))` |
| `emptyState(text, {title, action})` | `emptyState("No alerts yet.", {action: button("Add alert")})` |
| `errorState(message, {onRetry, title})` | `errorState(e.message, {onRetry: load})` |
| `notice(text, {tone: "info"\|"warn"\|"error"})` | `notice("Results ignore delisted stocks.", {tone: "info"})` |
| `progressBar(label)`, `.set(done, total, text?)` | `bar.set(12, 50)` |
| `dialog / sheet / fullscreen({title, body, actions: [{label, variant, onSelect}], onClose})` → `{el, body, close}` | `onSelect` returning `false` keeps it open. `sheet`: bottom on narrow, right side on wide |
| `confirmDialog(message, {label, title})` → `Promise<bool>` | `if (await confirmDialog("Delete this list?")) ...` |
| `inlineConfirm(label, onConfirm, {question, ariaLabel, icon})` | `inlineConfirm("Delete", () => remove(id))`. Never `window.confirm` |
| `menu(label, items, {icon, iconOnly, variant})`; item `{label, onSelect, href, icon, confirm, checked}` | `menu("Actions", [{label: "Delete", confirm: "Delete it?", onSelect}])` |
| `toast(message, {tone: "error", action: {label, onSelect}, seconds})` | `toast("AAPL removed.")` |
| `chartTheme()` | `LightweightCharts.createChart(box, chartTheme())` |
| `lineChart([{name, data: [{time, value}], color: "--equity", type: "line"\|"area"\|"histogram"}], {height, format, label})` | `.setSeries(next)`, `.chart`; call `.remove()` in `unmount` |
| `sparkline(values, {width, height, label})` | `sparkline(row.closes)` |
| `heatmap([{label, value, sub, href, onSelect}], {max, suffix, digits})` | `heatmap(sectors.map(s => ({label: s.sector, value: s.change_1d})), {max: 3})` |

`dom.js` keeps `el, build, say, link, tickerLink, css, loadStyle`. There is no `table` helper any more: use `dataTable`.
`say(node, text, isError)` is for one-line results next to a form; give the node `role="status"`.

### dataTable

```js
const table = dataTable({
  label: "Plans", rows, key: (r) => r.id, href: (r) => ctx.href("chart", r.symbol),
  actions: (r) => [{ label: "Delete", confirm: `Delete the ${r.symbol} plan?`, onSelect: () => remove(r) }],
  empty: "No trade plans yet.", sort, onSort: (s) => sort = s, pageSize: 100, rowClass: (r) => "",
  columns: [
    { key: "symbol", label: "Ticker", cell: (r) => [el("b", r.symbol), el("small", r.name ?? "")], value: (r) => r.symbol },
    { key: "rr", label: "R:R", numeric: true, priority: 1, cell: (r) => num(r.rr), value: (r) => r.rr },
    { key: "notes", label: "Notes", wide: true },
  ],
});
```

- First column is the row title and, with `href`, the row's link. `cell` draws, `value` sorts (N/A always last).
- `priority` 1: first line of the narrow list, unlabelled (at most two). 2 (default): second line with its label.
  3: hidden in the list and first to go when space is short. `wide`: own full line in the list.
- It becomes a list by itself when its box is under 500px or the table would not fit. Sorting moves to a menu
  there (tables with five or more rows).
- `setRows` keeps sort, page size and keyboard focus. Do not rebuild the table to update it.

## States and wording

Every data area has all of: loading (`loading`, or `skeleton()` in a cell), empty (say what will appear and how to
add it), error (`errorState` with `onRetry`; what happened and what to do), stale (`statusBadge`, keep the old
numbers). Missing value: `N/A` with its reason. Plain short sentences, no exclamation marks, no emoji.
An aborted request has an empty message: show nothing (`if (ctx.signal.aborted) return;`).

## Page skeleton

```js
import { el } from "../core/dom.js";
import { dataTable, errorState, loading, pageHeader } from "../core/ui.js";

export const title = "Plans";
export const nav = "Plans";
export const group = "Trading";
export const icon = "plan";

export async function mount(root, { arg, query }, ctx) {
  const box = el("div");
  root.append(pageHeader("Trade plans"), box);
  async function load() {
    box.replaceChildren(loading("Loading plans"));
    try {
      const rows = await ctx.api("/plans");
      box.replaceChildren(dataTable({ label: "Plans", rows, empty: "No trade plans yet.",
        columns: [{ key: "symbol", label: "Ticker" }] }));
    } catch (e) {
      if (!ctx.signal.aborted) box.replaceChildren(errorState(e.message, { onRetry: load }));
    }
  }
  await load();
}
```

## Do and do not

| Do | Do not |
|---|---|
| Stat strip for headline figures | Card grid of big numbers |
| One primary button per view | Several accent buttons side by side |
| `change()` for direction | Colour a status, error or button green or red |
| `menu` or `inlineConfirm` for row actions | `window.confirm`, `alert` |
| `fullscreen` for a full-screen chart, `sheet` for filters on phones | Your own overlay or z-index |
| Tokens | Hex colours, new font sizes, shadows |

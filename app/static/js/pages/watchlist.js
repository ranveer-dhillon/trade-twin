// Named watchlists.
import { send } from "../core/api.js";
import { build, el, say } from "../core/dom.js";
import { SETUP, fmt, price, when } from "../core/format.js";
import { button, change, chip, confirmDialog, dataTable, dialog, emptyState, errorState, field, input, loading, menu,
  notice, pageHeader, progressBar, segmented, sheet, skeleton, statusBadge, tabs, toast } from "../core/ui.js";
import { picker } from "../charts/picker.js";
import { loadState, saveState } from "../charts/state.js";

export const title = "Watchlist";
export const nav = "Watchlist";
export const group = "Research";
export const icon = "list";
export const styles = true;

const AUTO = 30;  // tickers fetched one by one without being asked
const COLS = [["change_1d", "1 day", "%", 1], ["change_20d", "20 sessions", "%", 2], ["rsi", "RSI", "n", 2], ["from_high", "From 52w high", "%", 3], ["rel_volume", "Volume ÷ avg", "x", 3], ["pe", "P/E", "x", 3], ["revenue_growth", "Rev. growth", "%", 3], ["market_cap", "Market cap, sorted in CAD", "money", 3]];
const isIndex = (r) => r.kind === "INDEX" || r.symbol.startsWith("^");  // points, not money
const trend = (r) => r.uptrend == null ? "N/A" : r.uptrend ? "Up" : "Not up";
let leave = () => {};

// In the listing's currency, with the CAD figure the column is sorted by.
function marketCap(r) {
  if (r.market_cap == null) return "N/A";
  const box = el("span", `${fmt(r.market_cap, "money")} ${r.currency}`);
  if (r.currency !== "CAD") box.append(el("small", r.market_cap_cad == null ? "no CAD rate" : `${fmt(r.market_cap_cad, "money")} CAD`));
  return box;
}

const MARKUP = `
<div id="head"></div>
<div id="listbar" class="listbar"></div>
<div id="tools" class="toolbar"></div>
<div id="watch-msg" role="status"></div>
<div id="watch-table"></div>
<div id="watch-more"></div>`;

export async function mount(root, params, ctx) {
  const $ = build(root, MARKUP);
  const state = await loadState(ctx, "watchlist", { list: null });
  if (ctx.signal.aborted) return;
  let lists = [], table = null, sort = null, run = 0, earnings = {};
  const known = new Map(), tried = new Set();  // symbol -> {r} or {error}; fetched once per visit
  const current = () => lists.find((w) => w.id === state.list) ?? lists[0];
  const path = (list, symbol) => `/watchlists/${list.id}/items${symbol ? "/" + encodeURIComponent(symbol) : ""}`;
  const choose = (id) => { state.list = id; saveState(ctx, "watchlist", state); table = null; say($("watch-msg"), ""); refresh(); };

  $("head").append(pageHeader("Watchlist", { actions: button("New list", { icon: "plus", onClick: () => nameDialog("New list", "", async (name) => {
    const made = await ctx.api("/watchlists", send("POST", { name }));
    choose(made.id);
  }) }) }));

  const form = picker(ctx, { label: "Ticker to add", placeholder: "Add a ticker, e.g. SHOP.TO", submit: "Add", onPick: async (symbol) => {
    say($("watch-msg"), "Checking ticker…");
    // Words with spaces are a company name: splitting them into tickers would add the wrong ones.
    if (/\s/.test(symbol) && !/[,;:]/.test(symbol)) return suggest(symbol);
    try {
      const list = current() ?? { id: (await ctx.api("/watchlists", send("POST", { name: "Watchlist" }))).id, name: "Watchlist" };
      state.list = list.id;
      const r = await ctx.api(path(list), { ...send("POST", { symbols: [symbol] }), timeout: 60000 });
      if (r.rejected.length) return r.rejected[0].reason.startsWith("No data") ? suggest(symbol)
        : say($("watch-msg"), `${r.rejected[0].input}: ${r.rejected[0].reason}`, true);
      say($("watch-msg"), r.added.length ? `${r.added.join(", ")} added.` : `${r.existing.join(", ")} is already on this list.`);
      form.input.value = "";
      ctx.bus.emit("watchlist:changed", { symbol: r.added[0] ?? r.existing[0] });
      refresh();
    } catch (e) { say($("watch-msg"), e.message, true); }
  } });
  form.id = "watch-add";
  $("tools").append(form, button("Bulk add or import", { icon: "plus", onClick: bulk }));

  // Not a ticker: offer what the company search finds for it.
  async function suggest(typed) {
    let found = [];
    try { found = (await ctx.api("/search?q=" + encodeURIComponent(typed))).results.slice(0, 5); } catch { /* the message below still helps */ }
    if (ctx.signal.aborted || form.input.value.trim() !== typed) return;
    if (!found.length) return say($("watch-msg"), `No ticker or company found for ${typed}. Search with Ctrl K, or use Bulk add or import for several tickers.`, true);
    say($("watch-msg"), "");
    const box = el("div", "", { className: "chips" });
    box.append(...found.map((r) => chip(`${r.symbol} ${r.name}`, { onClick: () => { form.input.value = r.symbol; form.requestSubmit(); } })));
    $("watch-msg").append(el("p", `${typed} is not a ticker. Choose the company to add:`, { className: "small" }), box);
  }

  function nameDialog(title, value, save) {
    const name = field("Name", input({ value, maxLength: 40 }));
    const d = dialog({ title, body: name, actions: [{ label: "Cancel" }, { label: "Save", variant: "primary", onSelect: async () => {
      try { await save(name.querySelector("input").value); }
      catch (e) { name.setError(e.message); return false; }
    } }] });
    name.querySelector("input").onkeydown = (e) => { if (e.key === "Enter") d.el.querySelector(".dialog-foot .btn-primary").click(); };
  }

  function drawLists() {
    const bar = $("listbar"), list = current(), had = bar.contains(document.activeElement);
    if (!list) return bar.replaceChildren();
    const at = lists.indexOf(list);
    const move = async (position) => {
      try { await ctx.api(`/watchlists/${list.id}`, send("PATCH", { position })); refresh(); }
      catch (e) { say($("watch-msg"), e.message, true); }
    };
    bar.replaceChildren(
      tabs(lists.map((w) => ({ value: w.id, label: `${w.name} (${w.items.length})` })), list.id, (id) => choose(+id), { label: "Watchlists" }),
      menu(`Change the list ${list.name}`, [
        { label: "Rename", onSelect: () => nameDialog("Rename list", list.name, async (name) => { await ctx.api(`/watchlists/${list.id}`, send("PATCH", { name })); refresh(); }) },
        at > 0 && { label: "Move left", onSelect: () => move(at - 1) },
        at < lists.length - 1 && { label: "Move right", onSelect: () => move(at + 1) },
        { label: "Delete list", icon: "trash", onSelect: async () => {
          if (!await confirmDialog(`Delete the list ${list.name} and its ${list.items.length} ${list.items.length === 1 ? "ticker" : "tickers"}?`)) return;
          try { await ctx.api(`/watchlists/${list.id}`, { method: "DELETE" }); toast(`${list.name} deleted.`); ctx.bus.emit("watchlist:changed", {}); choose(null); }
          catch (e) { say($("watch-msg"), e.message, true); }
        } },
      ].filter(Boolean)));
    bar.firstChild.set(list.id);
    if (had) bar.querySelector("[aria-selected=true]")?.focus();
  }

  async function act(method, list, symbol, body, done) {
    try {
      await ctx.api(path(list, symbol), body ? send(method, body) : { method });
      if (done) toast(done);
      ctx.bus.emit("watchlist:changed", { symbol });
      await refresh();
    } catch (e) { say($("watch-msg"), e.message, true); }
  }

  function actions(row) {
    const list = current(), at = list.items.findIndex((i) => i.symbol === row.symbol);
    const others = lists.filter((w) => w.id !== list.id);
    const place = (position) => { if (sort) { sort = null; table = null; } act("PATCH", list, row.symbol, { position }); };
    return [
      { label: "Edit note", onSelect: () => noteDialog(list, row) },
      !sort && at > 0 && { label: "Move up", onSelect: () => place(at - 1) },
      !sort && at < list.items.length - 1 && { label: "Move down", onSelect: () => place(at + 1) },
      ...others.map((w) => ({ label: `Move to ${w.name}`, onSelect: () => act("PATCH", list, row.symbol, { move_to: w.id }, `${row.symbol} moved to ${w.name}.`) })),
      ...others.map((w) => ({ label: `Copy to ${w.name}`, onSelect: () => act("PATCH", list, row.symbol, { copy_to: w.id }, `${row.symbol} copied to ${w.name}.`) })),
      { label: "Remove", icon: "trash", onSelect: () => act("DELETE", list, row.symbol, null, `${row.symbol} removed.`) },
    ].filter(Boolean);
  }

  function noteDialog(list, row) {
    const note = field(`Note for ${row.symbol}`, el("textarea", "", { value: row.note, maxLength: 200 }));
    dialog({ title: "Note", body: note, actions: [{ label: "Cancel" }, { label: "Save", variant: "primary", onSelect: async () => {
      try { await ctx.api(path(list, row.symbol), send("PATCH", { note: note.querySelector("textarea").value })); refresh(); }
      catch (e) { note.setError(e.message); return false; }
    } }] });
  }

  const cell = (show) => (row) => row.r ? show(row.r) : row.error ? "N/A" : skeleton();
  const make = (rows) => dataTable({
    label: "Watchlist", rows, sort, onSort: (s) => sort = s, key: (r) => r.symbol, href: (r) => ctx.href("chart", r.symbol), actions,
    empty: "This list is empty. Add a ticker above, or use Bulk add or import.",
    columns: [
      { key: "symbol", label: "Ticker", value: (r) => r.symbol, cell: (r) => [el("b", r.symbol), el("small", r.r?.name ?? ""), r.note ? el("small", `Note: ${r.note}`, { className: "note-inline" }) : ""] },
      { key: "close", label: "Price", numeric: true, priority: 1, value: (r) => r.r?.close, cell: cell((r) => price(r.close, isIndex(r) ? null : r.currency)) },
      ...COLS.map(([k, label, u, priority]) => ({ key: k, label, numeric: true, priority,
        value: (r) => k === "market_cap" ? r.r?.market_cap_cad : r.r?.[k],
        cell: cell((r) => k === "change_1d" ? change(r[k], { digits: 1 }) : k === "market_cap" ? marketCap(r) : fmt(r[k], u)) })),
      { key: "uptrend", label: "Trend", priority: 3, value: (r) => r.r && trend(r.r), cell: cell(trend) },
      { key: "setups", label: "Setup", value: (r) => r.r?.setups.join(), cell: cell((r) => r.setups.map((s) => SETUP[s]).join(", ") || "None") },
      { key: "earnings", label: "Earnings", value: (r) => earnings[r.symbol]?.next, cell: (r) => {
        const e = earnings[r.symbol];
        if (e?.next) return `${e.next}${e.estimated ? " (est.)" : ""}`;
        return e === undefined ? "N/A" : e === null ? "N/A, not looked up" : "N/A, no date known";
      } },
      { key: "as_of", label: "Data", wide: true, value: (r) => r.r?.as_of, cell: (row) => {
        if (row.error) return el("span", row.error);
        if (!row.r) return el("span", "Not loaded yet");
        const r = row.r, box = el("span"), date = el("span", `${r.as_of} close `, { className: "as-of" });
        box.append(date);
        if (r.status === "stale") date.append(statusBadge("stale"));
        box.append(el("small", r.warning ?? `fetched ${when(r.fetched_at)}`));
        return box;
      } },
      // Its own full line in the phone list; in the table the note sits under the ticker.
      { key: "note", label: "Note", wide: true, sortable: false, cell: (r) => r.note }],
  });

  const rowsOf = (list) => list.items.map((i) => ({ symbol: i.symbol, note: i.note, ...known.get(i.symbol) }));

  // One at a time: a slow or failing ticker never hides the others, and the source is not flooded.
  async function fill(id, list, symbols) {
    for (const symbol of symbols) {
      tried.add(symbol);
      let result;
      try { result = { r: await ctx.api("/row/" + encodeURIComponent(symbol)) }; }
      catch (e) { result = { error: e.message }; }
      if (id !== run || ctx.signal.aborted) return;
      known.set(symbol, result);
      table?.setRows(rowsOf(list));
    }
  }

  async function refresh() {
    const id = ++run, box = $("watch-table");
    if (!table) box.replaceChildren(loading("Loading watchlist", 5));
    $("watch-more").replaceChildren();
    let list, cached;
    try {
      lists = await ctx.api("/watchlists");
      if (id !== run) return;
      list = current();
      drawLists();
      if (!list) { table = null; return box.replaceChildren(emptyState("You have no watchlists. Add a ticker above or make a new list.")); }
      cached = await ctx.api(`/watchlists/${list.id}/rows`);
    } catch (e) {
      if (id !== run || ctx.signal.aborted) return;
      table = null;
      return box.replaceChildren(errorState(e.message, { onRetry: refresh }));
    }
    if (id !== run) return;
    for (const r of cached.rows) if (!known.get(r.symbol)?.r || known.get(r.symbol).r.fetched_at < r.fetched_at) known.set(r.symbol, { r });
    if (table) table.setRows(rowsOf(list));
    else box.replaceChildren(table = make(rowsOf(list)));
    if (list.items.length) {
      ctx.api("/earnings?symbols=" + encodeURIComponent(list.items.slice(0, 500).map((i) => i.symbol).join(",")))
        .then((e) => { if (id === run) { earnings = e; table?.setRows(rowsOf(list)); } })
        .catch(() => { /* the column says N/A */ });
    }
    // Rows from downloaded data that are old or lack fundamentals are fetched again, once per visit.
    const wanting = [...cached.missing,
      ...cached.rows.filter((r) => { const k = known.get(r.symbol).r; return k.status === "stale" || (k.kind === "EQUITY" && k.has_fundamentals === false); }).map((r) => r.symbol)].filter((s) => !tried.has(s));
    if (wanting.length > AUTO) {
      const rest = wanting.slice(AUTO);
      $("watch-more").append(button(`Load details for ${rest.length} more ${rest.length === 1 ? "ticker" : "tickers"}`, { onClick: (e) => { e.currentTarget.remove(); fill(id, list, rest); } }));
    }
    await fill(id, list, wanting.slice(0, AUTO));
  }

  /* ---------- bulk add ---------- */
  function bulk() {
    const list = current();
    if (!list) return say($("watch-msg"), "Make a list first.", true);
    let kind = "tickers", stop = false, busy = false;
    const text = el("textarea", "", { rows: 7, spellcheck: false, placeholder: "AAPL, MSFT, SHOP.TO" });
    const entry = field("Tickers", text, { hint: "Separate with commas, spaces or new lines. TSX tickers end in .TO." });
    const file = input({ type: "file", accept: ".csv,.tsv,.txt,text/csv,text/plain" });
    const chooser = segmented([{ value: "tickers", label: "Tickers" }, { value: "csv", label: "CSV" }], kind, setKind, { label: "What you are adding" });
    function setKind(v) {
      kind = v; chooser.set(v);
      entry.querySelector("label").textContent = v === "csv" ? "CSV text" : "Tickers";
      entry.querySelector(".field-hint").textContent = v === "csv" ? "The first row needs a column headed Symbol or Ticker." : "Separate with commas, spaces or new lines. TSX tickers end in .TO.";
      text.placeholder = v === "csv" ? "Symbol,Name\nAAPL,Apple" : "AAPL, MSFT, SHOP.TO";
    }
    file.onchange = async () => {
      const f = file.files[0];
      if (!f) return;
      if (f.size > 2_000_000) return entry.setError("That file is over 2 MB.");
      text.value = await f.text();
      entry.setError("");
      setKind("csv");
    };
    const status = el("div");
    status.setAttribute("aria-live", "polite");
    const go = button("Add tickers", { variant: "primary", onClick: submit });
    const body = el("div", "", { className: "bulk" });
    body.append(chooser, entry, field("Or choose a CSV file", file), go, status);
    sheet({ title: `Add to ${list.name}`, body, onClose: () => { stop = true; } });

    function report(total) {
      const part = (heading, count, lines) => {
        if (!count) return null;
        const box = el("div"), ul = el("ul");
        ul.append(...lines.map((t) => el("li", t)));
        box.append(el("h3", `${heading} (${count})`), ul);
        return box;
      };
      const { added, existing, rejected } = total;
      return [part("Added", added.length, [added.join(", ")]), part("Already on the list", existing.length, [existing.join(", ")]),
        part("Not added", rejected.length, rejected.map((r) => `${r.input}: ${r.reason}`))].filter(Boolean);
    }

    async function submit() {
      if (busy) return;
      if (!text.value.trim()) return entry.setError(kind === "csv" ? "Paste CSV text or choose a file." : "Enter at least one ticker.");
      entry.setError("");
      busy = true; go.disabled = true; stop = false;
      status.replaceChildren(loading("Adding", 2));
      try {
        const total = await ctx.api(path(list), { ...send("POST", { ...(kind === "csv" ? { csv: text.value } : { symbols: [text.value] }), check: false }), timeout: 60000 });
        const unknown = total.unchecked;
        if (unknown.length) {
          const bar = progressBar("Checking new tickers");
          const cancel = button("Stop checking", { onClick: () => { stop = true; cancel.disabled = true; } });
          status.replaceChildren(el("p", `${total.added.length} added so far. Looking up ${unknown.length} ${unknown.length === 1 ? "ticker" : "tickers"} not seen before, one at a time.`), bar, cancel);
          let done = 0;
          for (const symbol of unknown) {
            bar.set(done, unknown.length, `Checking ${symbol}, ${done + 1} of ${unknown.length}`);
            if (stop) break;
            const r = await ctx.api(path(list), { ...send("POST", { symbols: [symbol] }), timeout: 90000 });
            for (const k of ["added", "existing", "rejected"]) total[k].push(...r[k]);
            done += 1;
          }
          total.rejected.push(...unknown.slice(done).map((input) => ({ input, reason: "Not checked: stopped." })));
        }
        status.replaceChildren(...report(total));
      } catch (e) {
        status.replaceChildren(notice(e.message, { tone: "error" }));
      }
      busy = false; go.disabled = false;
      ctx.bus.emit("watchlist:changed", {});
      if (!ctx.signal.aborted) refresh();
    }
  }

  leave = () => { run++; };
  await refresh();
}

export function unmount() { leave(); leave = () => {}; }

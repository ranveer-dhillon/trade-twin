import { el } from "../core/dom.js";
import { send } from "../core/api.js";
import { compact, when } from "../core/format.js";
import { button, dataTable, errorState, loading, notice, pageHeader, progressBar, section, segmented, statStrip, statusBadge, toast } from "../core/ui.js";

export const title = "Data sources";
export const nav = "Data";
export const group = "System";
export const icon = "database";
export const styles = true;

const PAGE = 50;
const FILTERS = [{ value: "", label: "All" }, { value: "stale", label: "Stale" },
  { value: "failing", label: "Failing" }, { value: "inactive", label: "Inactive" }];
const JOBS = { refresh_prices: "Price refresh" };
let timer;

export function unmount() { clearTimeout(timer); }

export async function mount(root, params, ctx) {
  const summary = el("div"), jobs = el("div"), sources = el("div"), tickers = el("div"), more = el("div");
  const auto = downloadState("Automatic refresh after each close");
  const manual = downloadState("Full download");
  const startBtn = button("Download all lists", { onClick: () => act(() => ctx.api("/scan", send("POST", { lists: ["sp500", "tsx", "watchlist"] }))) });
  const stopBtn = button("Stop", { onClick: () => act(() => ctx.api("/scan", { method: "DELETE" })) });
  stopBtn.hidden = true;
  let filter = "", items = [], next = null, busy = false, table = null, latest = 0;
  const filterBox = segmented(FILTERS, filter, (v) => { filter = v; loadHealth(); }, { label: "Show tickers" });
  const refreshShown = button("Refresh shown", { onClick: () => refresh(items.slice(0, PAGE).map((i) => i.symbol)) });

  root.append(pageHeader("Data sources"), summary,
    section("Downloads", { actions: [startBtn, stopBtn] }, auto.box, manual.box, jobs),
    section("Sources", {}, sources),
    section("Tickers", { actions: refreshShown }, filterBox, tickers, more));

  async function act(run) {
    try { await run(); } catch (e) { toast(e.message, { tone: "error" }); }
    poll();
  }

  async function refresh(symbols) {
    if (!symbols.length) return;
    await act(async () => {
      const r = await ctx.api("/health/refresh", send("POST", { symbols }));
      toast(r.queued ? `Refreshing ${r.queued} ${r.queued === 1 ? "ticker" : "tickers"}.` : "Already in the queue.");
    });
  }

  // The plain sentence, with the source's own wording one tap away.
  function problem(lead, text, detail, after = "") {
    const box = el("span", `${lead}${text}${after}`);
    if (detail && detail !== text) {
      const more = el("details", "", { className: "tech" });
      more.append(el("summary", "Technical detail"), el("p", detail, { className: "muted small" }));
      box.append(more);
    }
    return box;
  }

  function makeTable() {
    return dataTable({
      label: "Tickers", rows: items, key: (i) => i.symbol, href: (i) => ctx.href("chart", i.symbol), pageSize: 500,
      empty: filter ? "No tickers match this filter." : "Nothing downloaded yet. Use Download all lists.",
      actions: (i) => [{ label: "Refresh", onSelect: () => refresh([i.symbol]) }],
      columns: [
        { key: "symbol", label: "Ticker", cell: (i) => el("b", i.symbol) },
        { key: "status", label: "State", priority: 1, cell: (i) => i.status ? statusBadge(i.status, i.inactive ? "Inactive" : undefined) : "No data" },
        { key: "last_bar", label: "Last bar", cell: (i) => i.last_bar ?? "N/A" },
        { key: "fetched_at", label: "Fetched", cell: (i) => when(i.fetched_at) },
        { key: "failure_count", label: "Problem", wide: true,
          cell: (i) => i.failure_count ? problem(`Failed ${i.failure_count} ${i.failure_count === 1 ? "time" : "times"} in a row, last ${when(i.last_error_at)}. `, i.last_error_text ?? "", i.last_error)
            : i.inactive ? `No new prices since ${i.last_bar}. It may be delisted or halted.` : "None" },
      ],
    });
  }

  function showSummary(s) {
    summary.replaceChildren(statStrip([
      { label: "Tickers", value: String(s.tickers) }, { label: "Current", value: String(s.current) },
      { label: "Delayed", value: String(s.delayed), sub: "Session not finished" },
      { label: "Stale", value: String(s.stale) }, { label: "Failing", value: String(s.failing) },
      { label: "Inactive", value: String(s.inactive) },
      { label: "Database", value: compact(s.db_bytes) + "B", sub: `${compact(s.bars)} price rows` },
    ]));
  }

  async function loadHealth(append = false) {
    const run = ++latest;
    if (!append && !table) tickers.replaceChildren(loading("Loading tickers", 5));
    try {
      const query = new URLSearchParams({ limit: append ? PAGE : Math.min(Math.max(items.length, PAGE), 500) });
      if (filter) query.set("status", filter);
      if (append) query.set("before", next);
      const h = await ctx.api(`/health/data?${query}`);
      if (run !== latest) return;
      items = append ? items.concat(h.items) : h.items;
      next = h.next;
      showSummary(h.summary);
      table = makeTable();
      tickers.replaceChildren(table);
      refreshShown.disabled = !items.length;
      more.replaceChildren(...(next ? [button("Show more", { onClick: () => loadHealth(true) })] : []));
      jobs.replaceChildren(...h.jobs.filter((j) => j.last_error_at > (j.last_ok ?? "")).map((j) => {
        const box = notice("", { tone: "error" });
        box.lastChild.append(problem(`${JOBS[j.name] ?? `The job ${j.name.replaceAll("_", " ")}`} failed ${when(j.last_error_at)}. `, j.last_error_text, j.last_error));
        return box;
      }));
    } catch (e) {
      if (ctx.signal.aborted || run !== latest) return;
      table = null;
      summary.replaceChildren(); more.replaceChildren();
      tickers.replaceChildren(errorState(e.message, { onRetry: () => loadHealth() }));
    }
  }

  async function loadSources() {
    sources.replaceChildren(loading("Loading data sources", 5));
    try {
      const s = await ctx.api("/sources");
      sources.replaceChildren(dataTable({
        label: "Data sources", rows: s.sources, key: (x) => x.id,
        columns: [
          { key: "id", label: "Source", cell: (x) => el("b", x.name), value: (x) => x.name },
          { key: "use", label: "Used for", wide: true },
          { key: "last_ok", label: "Last success", cell: (x) => when(x.last_ok), value: (x) => x.last_ok },
          { key: "last_error", label: "Last error", wide: true, value: (x) => x.last_error_at,
            cell: (x) => x.last_error ? problem(`${when(x.last_error_at)}: `, x.last_error_text, x.last_error, x.last_ok > x.last_error_at ? " Working since." : "") : "None" },
          { key: "note", label: "Notes", wide: true }],
      }));
    } catch (e) { if (!ctx.signal.aborted) sources.replaceChildren(errorState(e.message, { onRetry: loadSources })); }
  }

  async function poll() {
    clearTimeout(timer);
    let working = false;
    try {
      const s = await ctx.api("/scan");
      const a = s.auto;
      auto.show(a.running, a.done, a.total, a.running ? `now ${a.current}` : "",
        [a.message ?? "Checks every 5 minutes for tickers missing the latest close.",
          a.finished_at && `Last run ${when(a.finished_at)}.`, a.queued && `${a.queued} requested by you still to do.`].filter(Boolean).join(" "));
      manual.show(s.running, s.done, s.total, s.running ? `now ${s.current ?? "starting"}` : "",
        [s.running ? "" : s.message ?? "Not run since the app started. Downloads every list, about 15 minutes the first time.",
          s.failed.length && `${s.failed.length} failed, latest ${s.failed.at(-1).symbol}: ${s.failed.at(-1).error}`].filter(Boolean).join(" "));
      startBtn.disabled = s.running;
      working = s.running || a.running || a.queued > 0;
      stopBtn.hidden = !(s.running || a.running);
      if (busy && !working) loadHealth();
      busy = working;
    } catch (e) {
      if (ctx.signal.aborted) return;
      auto.show(false, 0, 0, "", e.message);
    }
    if (!ctx.signal.aborted && root.isConnected) timer = setTimeout(poll, working ? 2000 : 15000);
  }

  await Promise.all([loadHealth(), loadSources(), poll()]);
}

function downloadState(name) {
  const bar = progressBar(name), text = el("p", "", { className: "small muted" });
  bar.hidden = true;
  const box = el("div", "", { className: "download" });
  box.append(el("h3", name), bar, text);
  return {
    box,
    show(running, done, total, now, message) {
      bar.hidden = !running;
      if (running) bar.set(done, total, `${done} of ${total}, ${now}`);
      text.textContent = message;
    },
  };
}

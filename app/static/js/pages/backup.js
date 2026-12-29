import { el } from "../core/dom.js";
import { num, when } from "../core/format.js";
import { button, confirmDialog, dataTable, errorState, field, input, loading, notice, pageHeader, section } from "../core/ui.js";

export const title = "Backup and export";
export const nav = "Backup";
export const group = "System";
export const icon = "download";
export const styles = true;

const EXPORTS = [["executions", "Trades"], ["plans", "Trade plans"], ["journal", "Journal"], ["watchlists", "Watchlists"]];
const WARNING = "This replaces your trades, plans, journal, watchlists, alerts and settings with what is in the file. A copy of the current data is saved first.";

export async function mount(root, params, ctx) {
  const download = (text, path) => {
    const a = button(text, { href: "/api" + path, icon: "download" });
    a.setAttribute("download", "");
    return a;
  };
  const row = (...nodes) => { const box = el("div", "", { className: "toolbar" }); box.append(...nodes); return box; };
  const hint = (text) => el("p", text, { className: "muted small" });

  /* ---------- restore ---------- */
  const result = el("div");
  result.setAttribute("aria-live", "polite");
  const file = input({ type: "file", accept: ".db,application/vnd.sqlite3,application/octet-stream" });
  const picker = field("Backup file (.db)", file);
  const restore = button("Restore from file", { variant: "danger", onClick: () => {
    if (!file.files[0]) return picker.setError("Choose a backup file first.");
    picker.setError("");
    run(`Restore ${file.files[0].name}?`, "/restore", { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file.files[0] });
  } });
  async function run(heading, path, options) {
    if (!await confirmDialog(`${heading} ${WARNING}`, { label: "Restore", title: "Restore backup" })) return;
    restore.disabled = true;
    result.replaceChildren(loading("Checking and restoring the backup", 2));
    try {
      const r = await ctx.api(path, { ...options, timeout: 600000 });
      const done = notice(`Restored. ${r.kept_prices ? "The backup had no prices, so the downloaded prices were kept. " : ""}The data from before is in ${r.safety_copy}.`, { tone: "info" });
      result.replaceChildren(done, button("Reload Swingdesk", { variant: "primary", onClick: () => location.reload() }));
      load();
    } catch (e) {
      result.replaceChildren(notice(`Not restored. ${e.message}`, { tone: "error" }));
    }
    restore.disabled = false;
  }

  /* ---------- kept copies ---------- */
  const where = hint("");
  const copies = dataTable({
    label: "Kept copies", key: (f) => f.name, empty: "No copies yet. The first daily copy is made while Swingdesk runs.",
    columns: [
      { key: "name", label: "File", cell: (f) => el("b", f.name), value: (f) => f.name },
      { key: "size_mb", label: "Size", numeric: true, priority: 1, cell: (f) => num(f.size_mb) + " MB", value: (f) => f.size_mb },
      { key: "kind", label: "Kind", cell: (f) => f.kind },
      { key: "modified_at", label: "Saved", cell: (f) => when(f.modified_at), value: (f) => f.modified_at },
    ],
    actions: (f) => [
      { label: "Restore this copy", onSelect: () => run(`Restore ${f.name}?`, `/backups/${f.name}/restore`, { method: "POST" }) },
      { label: "Download", href: `/api/backups/${f.name}` }],
  });
  const list = el("div");
  list.append(loading("Loading kept copies"));
  async function load() {
    try {
      const r = await ctx.api("/backups");
      copies.setRows(r.files);
      where.textContent = `One copy of your data, without downloaded prices, is saved each day. The last 7 are kept in ${r.folder}. Before a restore a full copy is saved there too.`;
      list.replaceChildren(where, copies);
    } catch (e) {
      if (!ctx.signal.aborted) list.replaceChildren(errorState(e.message, { onRetry: load }));
    }
  }

  root.append(pageHeader("Backup and export"),
    section("Download a copy", {},
      row(download("Everything", "/backup"), download("Without downloaded prices", "/backup?prices=false")),
      hint("A database file with your trades, plans, journal and chart pictures, watchlists, alerts and settings. Sign-in sessions are left out. Downloaded prices make it much larger and can be fetched again. The file is not encrypted, so keep it private.")),
    section("Export to a spreadsheet", {},
      row(...EXPORTS.map(([name, text]) => download(`${text} CSV`, `/export/${name}.csv`))),
      hint("Text that a spreadsheet could run as a formula starts with an apostrophe.")),
    section("Restore", {}, row(picker, restore), result),
    section("Kept copies", {}, list));
  await load();
}

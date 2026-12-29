// Everything shown comes from the activity files. Text is only ever set as text, never as markup.
const $ = (id) => document.getElementById(id);
const saved = $("snapshot") ? JSON.parse($("snapshot").textContent) : null;
const SVG = "http://www.w3.org/2000/svg";
// The key in the link is kept for this tab only, then taken out of the address.
if (location.hash.length > 1 && !saved) { sessionStorage.setItem("key", location.hash.slice(1)); history.replaceState(null, "", "/"); }
const STATES = { working: "Working", waiting: "Waiting", finished: "Finished", quiet: "Quiet", asking: "Needs you", stopped: "Stopped" };
let session = null, selected = null, state = null, drawn = "", speaking = false, last = null, busy = false, offset = 0;
const shown = {};  // what each area was last drawn from, so an unchanged one is left alone
const changed = (k, v) => { const text = JSON.stringify(v); if (shown[k] === text) return false; shown[k] = text; return true; };

function el(tag, text = "", cls = "", ...kids) {
  const node = document.createElement(tag);
  if (text !== "") node.textContent = text;
  if (cls) node.className = cls;
  node.append(...kids);
  return node;
}
function svg(tag, attrs, ...kids) {
  const node = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  node.append(...kids);
  return node;
}
const now = () => saved ? state.now : Date.now() / 1000 + offset;
const clock = (t) => {
  if (!t) return "";
  const d = new Date(t * 1000), today = new Date(now() * 1000).toDateString() === d.toDateString();
  return d.toLocaleString([], today ? { hour: "numeric", minute: "2-digit" } : { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
};
function span(s) {
  s = Math.max(0, Math.round(s));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min`;
  return s < 172800 ? `${Math.floor(s / 3600)} h ${Math.floor(s % 3600 / 60)} min` : `${Math.floor(s / 86400)} days`;
}
const count = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;

async function get(path) {
  const r = await fetch(path, { signal: AbortSignal.timeout(20000), headers: { "X-Jarvis-Key": sessionStorage.getItem("key") ?? "" } });
  if (r.status === 401) throw new Error("key");
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

/* ---------- drawing ---------- */
function rosterRow(a) {
  const b = el("button", "", "", el("span", "", "row", el("span", a.name, "name"), el("span", STATES[a.status], `state ${a.status}`)));
  const when = a.status === "finished" ? `worked ${span(a.worked)}` : a.status === "quiet" ? `no activity for ${span(now() - a.last)}` : a.since ? `for ${span(now() - a.since)}` : "";
  b.append(el("span", a.status === "finished" && a.id !== "lead" ? `${when}, ${count(a.calls, "step")}` : a.status === "finished" ? a.doing : `${a.doing} (${when})`, "sub"));
  b.type = "button";
  b.dataset.id = a.id;
  b.setAttribute("aria-current", a.id === selected);
  return el("li", "", a.id === "lead" || a.parent === "lead" ? "" : "child", b);
}

function reactor(agents) {
  const box = $("reactor"), cx = 320, cy = 280, out = [];
  const live = agents.filter((a) => a.status === "working" || a.status === "asking" || a.status === "waiting").length;
  box.classList.toggle("still", !live);
  box.setAttribute("aria-label", `${count(agents.length - 1, "agent")} around the lead, ${live} active`);
  out.push(svg("circle", { cx, cy, r: 190, class: "faint" }), svg("circle", { cx, cy, r: 96, class: "faint" }),
    svg("circle", { cx, cy, r: 78, class: "arc spin", "stroke-width": 7, "stroke-dasharray": "38 11" }),
    svg("circle", { cx, cy, r: 60, class: "arc spin back", "stroke-width": 1.5, "stroke-dasharray": "90 18 20 18" }));
  const place = new Map([["lead", [cx, cy]]]), subs = agents.slice(1);
  subs.forEach((a, i) => { const t = -Math.PI / 2 + 2 * Math.PI * i / subs.length; place.set(a.id, [cx + 190 * Math.cos(t), cy + 190 * Math.sin(t), t]); });
  for (const a of subs) {
    const [x, y, t] = place.get(a.id), [px, py] = place.get(a.parent) ?? [cx, cy], fromLead = px === cx && py === cy;
    out.push(svg("line", { x1: fromLead ? cx + 98 * Math.cos(t) : px, y1: fromLead ? cy + 98 * Math.sin(t) : py, x2: x, y2: y, class: `spoke ${a.status === "working" ? "on" : ""}` }));
  }
  const middle = svg("text", { x: cx, y: cy + 6, class: "big", "text-anchor": "middle" });
  middle.textContent = live;
  const under = svg("text", { x: cx, y: cy + 28, "text-anchor": "middle" });
  under.textContent = "active";
  const lead = svg("g", { class: `node ${agents[0].status}`, "data-id": "lead" }, svg("circle", { cx, cy, r: 48, class: selected === "lead" ? "sel" : "faint" }), middle, under);
  out.push(lead);
  subs.forEach((a) => {
    const [x, y, t] = place.get(a.id), right = Math.cos(t) > 0.15, left = Math.cos(t) < -0.15;
    const g = svg("g", { class: `node ${a.status}`, "data-id": a.id }, svg("circle", { cx: x, cy: y, r: 11 }), svg("circle", { cx: x, cy: y, r: 5, class: "dot" }));
    if (a.id === selected) g.append(svg("circle", { cx: x, cy: y, r: 17, class: "sel" }));
    const label = svg("text", { x: x + (right ? 22 : left ? -22 : 0), y: right || left ? y + 4 : y + (Math.sin(t) > 0 ? 34 : -24), "text-anchor": right ? "start" : left ? "end" : "middle" });
    label.textContent = a.name.length > 15 ? a.name.slice(0, 14).trimEnd() + "…" : a.name;
    const tip = svg("title", {});
    tip.textContent = `${a.name}: ${STATES[a.status]}`;
    g.append(tip);
    if (subs.length <= 20 || a.id === selected) g.append(label);  // more would overlap; the list has every name
    out.push(g);
  });
  box.replaceChildren(...out);
}

function draw() {
  const { agents, events, session: s } = state;
  const picker = $("sessions");
  const options = state.sessions.map((x) => { const o = el("option", `${x.live ? "Active: " : ""}${x.title} (${x.folder}, ${clock(x.last)})`); o.value = x.id; return o; });
  if (document.activeElement !== picker) { picker.replaceChildren(...options); picker.value = s.id; }
  $("asked").textContent = s.asked ? `${s.asked}\n${clock(s.asked_at)}` : "None recorded.";
  $("count").textContent = agents.length > 1 ? `lead and ${count(agents.length - 1, "agent")}` : "lead only";
  const focus = document.activeElement?.dataset?.id;
  const rank = (a) => a.id === "lead" ? 0 : a.status === "asking" ? 1 : a.status === "working" ? 2 : 3;
  $("agents").replaceChildren(...[...agents].sort((a, b) => rank(a) - rank(b)).map(rosterRow));  // busy ones first
  if (focus) $("agents").querySelector(`[data-id="${CSS.escape(focus)}"]`)?.focus({ preventScroll: true });
  // Redrawing restarts the ring's motion, so only when something in it changed.
  const key = JSON.stringify([selected, agents.map((a) => [a.id, a.status, a.name])]);
  if (key !== drawn) { drawn = key; reactor(agents); }
  const sum = (k) => agents.reduce((n, a) => n + a[k], 0);
  $("totals").replaceChildren(...[["Steps taken", sum("calls")], ["Failed steps", sum("errors")], ["Reports in", agents.filter((a) => a.report).length], ["Tokens written", sum("tokens")]]
    .map(([k, v]) => el("div", "", "", el("dt", k), el("dd", v.toLocaleString()))));
  if (changed("events", events)) $("events").replaceChildren(...(events.length ? events.map((e) => el("li", "", "", el("time", clock(e.at)),
    el("span", "", "", el("span", e.text, e.kind), el("span", e.name, "sub")))) : [el("li", "Nothing yet.")]));
  $("source").textContent = `Read from ${state.source}. Read only. "Quiet" means nothing was recorded for two minutes: the agent may be on a long step, waiting for your permission, or stopped.`;
}

function drawDetail(a, d) {
  if (!changed("detail", [a.id, a.status, a.doing, d])) return;
  const box = $("detail"), inside = box.contains(document.activeElement) && document.activeElement.closest("details")?.dataset.k;
  const read = box.dataset.id === a.id ? box.querySelector(".clip")?.scrollTop ?? 0 : 0;
  const opened = [...box.querySelectorAll("details")].filter((x) => x.open).map((x) => x.dataset.k), top = box.dataset.id === a.id ? box.scrollTop : 0;
  const more = (k, title, ...kids) => { const n = el("details", "", "", el("summary", title), ...kids); n.dataset.k = k; n.open = opened.includes(k); return n; };
  const out = [el("h2", a.name), el("p", a.doing === STATES[a.status] ? a.doing : `${STATES[a.status]}: ${a.doing}`, a.status),
    el("p", [a.model, `started ${clock(a.started)}`, `worked ${span(a.worked)}`, `last activity ${clock(a.last)}`, count(a.calls, "step"), a.errors ? `${a.errors} failed` : ""].filter(Boolean).join(", "), "sub")];
  if (d.report) out.push(el("h3", "Its report"), el("p", d.report, "text clip"));
  else if (d.said) out.push(el("h3", "Last thing it said"), el("p", d.said, "text clip"));
  out.push(el("h3", "Latest steps"));
  const steps = el("ol", "", "steps");
  steps.append(...d.actions.slice(0, 25).map((x) => el("li", "", "", el("time", clock(x.at)), el("span", "", "", el("span", x.text, x.state === "failed" ? "failed" : x.state === "running" ? "working" : ""),
    el("span", `${x.tool}, ${x.state === "running" ? "no result yet" : x.state === "refused" ? "you said no" : x.state}${x.done_at ? ` in ${span(x.done_at - x.at)}` : ""}${x.detail ? `: ${x.detail}` : ""}`, "sub"), ...(x.command ? [el("code", x.command, "sub")] : [])))));
  out.push(d.actions.length ? steps : el("p", "No steps yet.", "sub"));
  if (d.files.length) out.push(more("files", `${count(d.files.length, "file")} changed with the editing tools`, ...d.files.map((f) => el("p", `${f.path} (${count(f.edits, "edit")})`, "sub"))));
  if (d.brief && a.id !== "lead") out.push(more("brief", "What it was asked to do", el("p", d.brief, "text")));
  box.replaceChildren(...out);
  box.dataset.id = a.id;
  box.scrollTop = top;
  if (box.querySelector(".clip")) box.querySelector(".clip").scrollTop = read;
  if (inside) box.querySelector(`details[data-k="${inside}"] summary`)?.focus({ preventScroll: true });
}

/* ---------- voice: only voices that run on this computer, so nothing read aloud is sent away ---------- */
const voices = () => globalThis.speechSynthesis?.getVoices().filter((v) => v.localService) ?? [];
function say(text) {
  const all = voices(), voice = all.find((v) => v.lang === "en-GB") ?? all.find((v) => v.lang.startsWith("en")) ?? all[0];
  if (!speaking || !voice) return;
  const u = new SpeechSynthesisUtterance(text);
  u.voice = voice;
  speechSynthesis.speak(u);
}
function announce() {
  const seen = new Map(state.agents.map((a) => [a.id, a.status]));
  if (last?.session === state.session.id) for (const a of state.agents) {
    const was = last.seen.get(a.id);
    if (was === undefined) say(`New agent: ${a.name}.`);
    else if (was !== a.status && a.status === "finished") say(a.id === "lead" ? "The lead has finished its turn." : `${a.name} has finished.`);
    else if (was !== a.status && a.status === "asking") say(`${a.name} has a question for you.`);
  }
  last = { session: state.session.id, seen };
}
$("voice").addEventListener("click", () => {
  if (!speaking && !voices().length) { $("voice").textContent = "No local voice"; return; }
  speaking = !speaking;
  $("voice").textContent = speaking ? "Voice on" : "Voice off";
  $("voice").setAttribute("aria-pressed", speaking);
  if (speaking) say("Jarvis online."); else speechSynthesis.cancel();
});

/* ---------- updating ---------- */
function link(text, bad = false) { if ($("link").textContent === text) return; $("link").textContent = text; $("link").className = bad ? "link bad" : "link"; }

async function refresh() {
  if (busy) return;
  busy = true;
  try {
    const asked = session;
    const next = saved ? saved.state : await get("/api/state" + (session ? `?session=${encodeURIComponent(session)}` : ""));
    if (asked !== session) return;
    if (next.unknown) { session = null; return; }
    state = next;
    session ??= state.session?.id ?? null;  // stay on it when another session becomes busier
    offset = saved ? 0 : state.now - Date.now() / 1000;
    link(saved ? `Saved ${new Date(state.now * 1000).toLocaleString()}` : "Live");
    $("main").hidden = !state.session;
    $("notice").hidden = !!state.session;
    if (!state.session) {
      $("notice").textContent = `No Claude Code activity found in ${state.source}.\nStart a session with Claude Code on this computer and it appears here. Sessions that run in the cloud are not recorded on this computer.`;
      return;
    }
    if (!state.agents.some((a) => a.id === selected)) selected = (state.agents.find((a) => a.status === "asking") ?? state.agents[0]).id;
    draw();
    announce();
    const id = selected, d = saved ? saved.agents[id] : await get(`/api/agent?session=${encodeURIComponent(state.session.id)}&id=${encodeURIComponent(id)}`);
    if (id === selected) drawDetail(state.agents.find((a) => a.id === id), d);
  } catch (e) {
    link(e.message === "key" ? "Locked" : "Not connected. Is Jarvis still running?", true);
    if (e.message === "key") {
      $("main").hidden = true;
      $("notice").hidden = false;
      $("notice").textContent = "Open the whole link shown in the Jarvis window. It changes each time Jarvis starts.";
    }
  } finally { busy = false; }
}
async function choose(id, jump) {
  selected = id;
  while (busy) await new Promise((r) => setTimeout(r, 30));
  await refresh();
  if (jump && matchMedia("(max-width: 1180px)").matches) $("detail").scrollIntoView({ block: "start" });
}
for (const area of ["agents", "reactor"]) $(area).addEventListener("click", (e) => { const n = e.target.closest("[data-id]"); if (n) choose(n.dataset.id, true); });
$("sessions").addEventListener("change", async (e) => { session = e.target.value; selected = null; while (busy) await new Promise((r) => setTimeout(r, 30)); refresh(); });
await refresh();
if (!saved) setInterval(() => { if (!document.hidden) refresh(); }, 2000);

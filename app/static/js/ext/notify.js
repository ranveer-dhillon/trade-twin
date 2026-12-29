// New alert events: a browser notification when allowed, otherwise a message inside the app, and an
// unseen count in the top bar. Several open tabs share what has been shown, so each event is shown once.
import { send } from "../core/api.js";
import { el, loadStyle } from "../core/dom.js";
import { icon, toast } from "../core/ui.js";

const EVERY = 30000, DONE = "notify.done";
// An id can return after a restore, so the time it fired is part of the key.
const key = (e) => `${e.id}:${e.at}`;

/** "insecure" | "unsupported" | "default" | "granted" | "denied" */
export function permission() {
  if (!window.isSecureContext) return "insecure";
  return "Notification" in window ? Notification.permission : "unsupported";
}
/** Call only from a click. */
export const askPermission = () => permission() === "default" ? Notification.requestPermission() : Promise.resolve(permission());

const shown = () => { try { return JSON.parse(localStorage.getItem(DONE)) ?? []; } catch { return []; } };

export function start({ api, bus, navigate }) {
  loadStyle("ext/notify");
  const count = el("span", "", { className: "alert-count", hidden: true });
  const bell = el("a", "", { href: "#alerts", className: "btn btn-quiet btn-icon alert-bell" });
  bell.append(icon("bell"), count);
  const badge = (n) => {
    count.hidden = !n;
    count.textContent = n > 49 ? "50+" : n;
    bell.setAttribute("aria-label", n ? `Alerts, ${n > 49 ? "50 or more" : n} unseen` : "Alerts");
    bell.title = bell.getAttribute("aria-label");
  };
  badge(0);
  document.getElementById("top-actions").prepend(bell);

  async function open(event) {
    navigate("chart", event.symbol);
    try { await api("/alerts/events/seen", send("POST", { ids: [event.id] })); } catch { /* stays unseen */ }
    check();
  }
  const inApp = (events) => events.length > 3
    ? toast(`${events.length} new alerts.`, { seconds: 15, action: { label: "View", onSelect: () => navigate("alerts") } })
    : events.forEach((e) => toast(e.message, { seconds: 15, action: { label: "Open chart", onSelect: () => open(e) } }));

  function notify(events) {
    if (permission() !== "granted") return inApp(events);
    const many = events.length > 3;
    try {
      for (const e of many ? [events[0]] : events) {
        const n = new Notification(many ? `${events.length} new alerts` : `${e.symbol} alert`,
          { body: many ? events.map((x) => x.symbol).join(", ") : e.message, tag: "swingdesk-" + key(e) });
        n.onclick = () => { window.focus(); n.close(); many ? navigate("alerts") : open(e); };
      }
    } catch { inApp(events); }  // some phone browsers only allow notifications from a service worker
  }

  // Take the events nobody has shown yet. A hidden tab leaves in-app messages to a visible one.
  function claim(events) {
    const done = shown(), fresh = events.filter((e) => !done.includes(key(e)));
    if (!fresh.length || (permission() !== "granted" && document.visibilityState !== "visible")) return [];
    localStorage.setItem(DONE, JSON.stringify([...done, ...fresh.map(key)].slice(-500)));
    return fresh;
  }

  let busy = false;
  async function check() {
    if (busy || location.hash.startsWith("#login")) return;
    busy = true;
    try {
      const events = await api("/alerts/events?unseen=true&limit=50");
      badge(events.length);
      const take = () => claim(events);
      const fresh = navigator.locks ? await navigator.locks.request("swingdesk-notify", take) : take();
      if (fresh.length) notify(fresh);
    } catch { /* the next check tries again */ } finally { busy = false; }
  }
  setInterval(check, EVERY);
  document.addEventListener("visibilitychange", () => document.visibilityState === "visible" && check());
  bus.on("alerts:changed", check);
  check();
}

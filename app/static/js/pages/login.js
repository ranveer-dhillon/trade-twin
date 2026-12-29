// Sign in and sign out for home network mode. With the mode off, this page only says so.
import { api, send } from "../core/api.js";
import { el, loadStyle } from "../core/dom.js";
import { button, check, dialog, errorState, field, input, loading, notice, pageHeader, toast } from "../core/ui.js";

const WANTED = "loginReturn";
// The shell sends a signed-out visitor to #login, so note where they were heading.
const remember = (hash) => { if (hash && !hash.startsWith("#login")) sessionStorage.setItem(WANTED, hash); };
remember(location.hash);
addEventListener("hashchange", (e) => remember(new URL(e.oldURL).hash));

// The shell adds the menu entry, which is how to sign out, only when there is a password.
export const required = api("/auth/status").then((s) => s.required, () => false);

export const title = "Sign in";
export const nav = null;
export const group = "System";
export const icon = "external";
export const styles = true;

// A full load restarts the header and background checks with the new session.
function go(hash) {
  history.replaceState(null, "", hash);
  location.reload();
}

function passwordFields() {
  const password = input({ type: "password", name: "password", autocomplete: "current-password", required: true, maxLength: 200 });
  const line = field("Password", password);
  const show = check("Show password");
  show.querySelector("input").onchange = (e) => { password.type = e.target.checked ? "text" : "password"; };
  const submit = button("Sign in", { variant: "primary", type: "submit" });
  const form = el("form", "", { className: "signin" });
  // Lets password managers save the entry.
  form.append(input({ name: "username", autocomplete: "username", value: "swingdesk", hidden: true }), line, show, submit);
  return { form, password, line, submit };
}

function submitPassword({ form, password, line, submit }, done) {
  form.onsubmit = async (e) => {
    e.preventDefault();
    submit.disabled = true;
    line.setError("");
    try {
      await api("/auth/login", send("POST", { password: password.value }));
      done();
    } catch (err) {
      submit.disabled = false;
      line.setError(err.message);
      password.select();
    }
  };
}

let asking = false;
// The session ran out while a page was open. The page stays underneath with whatever was typed.
export function signInAgain() {
  if (asking) return;
  asking = true;
  loadStyle("pages/login");
  const parts = passwordFields();
  const box = dialog({ title: "Your session ended. Sign in again.", body: [
    el("p", "This page stays as it is. After signing in, repeat what you were doing."), parts.form],
    onClose: () => { asking = false; } });
  submitPassword(parts, () => {
    box.close();
    toast("Signed in.");
    // A page that could not load is loaded again; a page with its content is left alone.
    if (document.querySelector("#view .state.error")) dispatchEvent(new HashChangeEvent("hashchange", { oldURL: location.href, newURL: location.href }));
  });
  parts.password.focus();
}

export async function mount(root, params, ctx) {
  const box = el("div", "", { className: "login" });
  root.append(box);

  async function load() {
    box.replaceChildren(loading("Checking sign-in"));
    let status;
    try { status = await ctx.api("/auth/status"); }
    catch (e) {
      if (!ctx.signal.aborted) box.replaceChildren(errorState(e.message, { onRetry: load }));
      return;
    }
    if (!status.required) {
      box.replaceChildren(pageHeader("Sign in"),
        el("p", "No password is needed: Swingdesk only answers on this computer. To use it from a phone, see home network setup in the README."));
    } else if (status.signed_in) {
      signOut();
    } else {
      signIn();
    }
  }

  function signOut() {
    const out = button("Sign out", { variant: "primary", onClick: async () => {
      out.disabled = true;
      try {
        await ctx.api("/auth/logout", send("POST", {}));
        sessionStorage.removeItem(WANTED);
        go("#login");
      } catch (e) {
        out.disabled = false;
        box.append(notice(e.message, { tone: "error" }));
      }
    } });
    box.replaceChildren(pageHeader("Signed in"), el("p", "This device stays signed in for up to 30 days, or until 7 days without use."), out);
  }

  function signIn() {
    root.classList.add("signed-out");  // hides menus that would only lead back here
    const parts = passwordFields();
    submitPassword(parts, () => go(sessionStorage.getItem(WANTED) || "#home"));
    const { form, password } = parts;
    box.replaceChildren(pageHeader("Sign in"), form);
    if (location.protocol === "http:" && !["localhost", "127.0.0.1"].includes(location.hostname)) {
      box.append(notice("This connection is not encrypted. Sign in only on a home network you trust.", { tone: "info" }));
    }
    password.focus();
  }

  await load();
}

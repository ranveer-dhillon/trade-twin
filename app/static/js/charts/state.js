// Remembered interface state (tabs, toggles, layout). Losing it is never an error.
import { send } from "../core/api.js";

export async function loadState(ctx, key, fallback) {
  try { return { ...fallback, ...((await ctx.api("/ui/" + key)).value ?? {}) }; }
  catch { return { ...fallback }; }
}
export const saveState = (ctx, key, value) => ctx.api("/ui/" + key, send("PUT", { value })).catch(() => {});

export const narrow = () => matchMedia("(max-width: 760px)").matches;

// Tiny publish/subscribe for cross-feature notices. Event names are listed in docs/ARCHITECTURE.md.
const listeners = new Map();
export const bus = {
  on(type, fn) {
    if (!listeners.has(type)) listeners.set(type, new Set());
    listeners.get(type).add(fn);
    return () => listeners.get(type).delete(fn);
  },
  emit(type, detail) {
    for (const fn of listeners.get(type) ?? []) {
      try { fn(detail); } catch (e) { console.error(type, e); }
    }
  },
};

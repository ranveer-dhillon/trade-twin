"""Background download of a stock list."""
import threading

from .providers.base import NotFound, ProviderError


class Scan:
    """Background download of a stock list. Safe to stop and restart: finished tickers stay cached."""

    def __init__(self, research):
        self.research, self.lock, self.stop = research, threading.Lock(), threading.Event()
        self.state = {"running": False, "done": 0, "total": 0, "current": None, "failed": [], "message": None}

    def start(self, lists):
        with self.lock:
            if self.state["running"]:
                return False
            symbols = self.research.symbols_for(lists)
            self.stop.clear()
            self.state = {"running": True, "done": 0, "total": len(symbols), "current": None, "failed": [], "message": None}
            threading.Thread(target=self._run, args=(symbols,), daemon=True).start()
            return True

    def _run(self, symbols):
        st, data, in_a_row = self.state, self.research.data, 0
        try:
            for s in symbols:
                if self.stop.is_set():
                    st["message"] = "Stopped. Downloaded data is kept."
                    break
                st["current"] = s
                try:
                    _, meta = self.research.snapshot(s, intraday=False)
                    statements = data.statements(s)
                    warning = meta["warning"] or statements["warning"]
                except NotFound as e:
                    warning, in_a_row = str(e), 0  # the source is fine; this ticker is not
                    st["failed"].append({"symbol": s, "error": warning})
                    st["done"] += 1
                    continue
                except ProviderError as e:
                    warning = str(e)
                if warning:
                    st["failed"].append({"symbol": s, "error": warning})
                    in_a_row += 1
                else:
                    in_a_row = 0
                st["done"] += 1
                if data.rate_limited() or in_a_row >= 5:
                    st["message"] = f"Paused early because the source stopped answering: {warning}. Try again later; progress is kept."
                    break
            else:
                st["message"] = "Finished."
        except Exception as e:  # never leave the screen saying "running" after a crash
            st["message"] = f"Stopped by an error: {type(e).__name__}: {e}"
            raise
        finally:
            st["running"], st["current"] = False, None

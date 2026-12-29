"""Background downloads: the manual download of a stock list, the automatic refresh after each close,
and on-request refreshes of single tickers."""
import logging
import threading
from datetime import datetime, timedelta

from .providers.base import NotFound, ProviderError

log = logging.getLogger(__name__)

MAX_IN_A_ROW = 5


class Scan:
    """Safe to stop and restart: finished tickers stay cached, and what is still due is read from the database."""

    def __init__(self, research):
        self.research, self.lock, self.stop = research, threading.Lock(), threading.Event()
        self.state = {"running": False, "done": 0, "total": 0, "current": None, "failed": [], "message": None}
        self.busy = threading.Lock()  # held while downloading, so the two downloads never overlap
        self.auto = {"running": False, "done": 0, "total": 0, "current": None, "message": None,
                     "finished_at": None, "queued": 0}
        self.auto_stop = threading.Event()
        self.queue, self.worker = [], None

    # -- manual download ------------------------------------------------------------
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
        st = self.state
        try:
            with self.busy:  # waits for at most the one ticker the automatic refresh is on
                self._download(st, symbols)
        except Exception as e:  # never leave the screen saying "running" after a crash
            st["message"] = f"Stopped by an error: {type(e).__name__}: {e}"
            raise
        finally:
            st["running"], st["current"] = False, None

    def _download(self, st, symbols):
        data, in_a_row = self.research.data, 0
        for s in symbols:
            if self.stop.is_set():
                st["message"] = "Stopped. Downloaded data is kept."
                return
            st["current"] = s
            inactive = False
            try:
                _, meta = self.research.snapshot(s, intraday=False)
                statements = data.statements(s)
                inactive = meta["inactive"]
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
            in_a_row = in_a_row + 1 if warning and not inactive else 0
            st["done"] += 1
            if data.rate_limited() or in_a_row >= MAX_IN_A_ROW:
                st["message"] = f"Paused early because the source stopped answering: {warning}. Try again later; progress is kept."
                return
        st["message"] = "Finished."

    # -- automatic refresh ------------------------------------------------------------
    def due(self):
        """Downloaded tickers missing a completed session and worth asking for now. Held and watched first."""
        data = self.research.data
        now = data.now()
        with self.research.db.connect() as con:
            health = {r["symbol"]: r for r in con.execute("SELECT * FROM ticker_health")}
            first = {r[0] for r in con.execute("SELECT symbol FROM watchlist_items")}
            first |= {r[0] for r in con.execute(
                "SELECT symbol FROM executions GROUP BY symbol"
                " HAVING SUM(CASE side WHEN 'entry' THEN shares ELSE -shares END) > 0.000001")}
        out = []
        for symbol, o in data.overview().items():
            if not o["missing_session"]:
                continue
            if o["inactive"] and now - datetime.fromisoformat(o["checked_at"]) < timedelta(days=7):
                continue
            h = health.get(symbol)
            failures = h["failure_count"] if h else 0
            attempted = max(o["fetched_at"], h["last_error_at"] or "" if h else "")
            # 1 hour, doubling with each failure in a row, at most a day
            if now - datetime.fromisoformat(attempted) < timedelta(hours=min(2 ** max(failures - 1, 0), 24)):
                continue
            out.append((symbol not in first, o["fetched_at"], symbol))
        return [s for *_, s in sorted(out)]

    def refresh_due(self):
        """The background job."""
        st, data = self.auto, self.research.data
        if self.state["running"]:
            st["message"] = "Waiting for the manual download to finish."
            return
        if data.rate_limited():
            st["message"] = "Paused: the source asked us to slow down. It resumes by itself."
            return
        symbols = self.due()
        if not symbols:
            st["message"] = "Nothing to refresh."
            return
        self.auto_stop.clear()
        st.update(running=True, done=0, total=len(symbols), current=None, message=None)
        in_a_row = 0
        try:
            for s in symbols:
                if self.auto_stop.is_set():
                    st["message"] = "Stopped. It resumes at the next check."
                    break
                if self.state["running"] or not self.busy.acquire(blocking=False):
                    st["message"] = "Paused for the manual download."
                    break
                try:
                    st["current"] = s
                    try:
                        _, meta = self.research.snapshot(s, intraday=False)
                        failed = bool(meta["warning"]) and not meta["inactive"]
                    except ProviderError:
                        failed = True
                finally:
                    self.busy.release()
                st["done"] += 1
                in_a_row = in_a_row + 1 if failed else 0
                if data.rate_limited():
                    st["message"] = "Paused: the source asked us to slow down. It resumes by itself."
                    break
                if in_a_row >= MAX_IN_A_ROW:
                    st["message"] = "Paused: the source stopped answering. It tries again later."
                    break
            else:
                st["message"] = "Finished."
        finally:
            st.update(running=False, current=None, finished_at=data.now().isoformat(timespec="seconds"))

    # -- on request ------------------------------------------------------------
    def request(self, symbols):
        """Refresh these tickers now, in the background. Returns how many were added."""
        with self.lock:
            added = [s for s in dict.fromkeys(symbols) if s not in self.queue]
            self.queue += added
            self.auto["queued"] = len(self.queue)
            if self.queue and not (self.worker and self.worker.is_alive()):
                self.worker = threading.Thread(target=self._work, daemon=True)
                self.worker.start()
        return len(added)

    def _work(self):
        while True:
            with self.lock:
                if not self.queue:
                    self.worker = None
                    return
                symbol = self.queue[0]
            try:
                self.research.data.daily(symbol, force=True)
                self.research.snapshot(symbol, intraday=False)
            except ProviderError:
                pass  # recorded against the ticker and the source
            except Exception:
                log.exception("Could not refresh %s", symbol)
            with self.lock:
                self.queue.remove(symbol)
                self.auto["queued"] = len(self.queue)

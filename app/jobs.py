"""Periodic background work. A route module exposes `jobs(ctx) -> list[Job]`; the app starts
and stops them. Each job has its own thread, and a failure never ends the loop."""
import logging
import threading
from dataclasses import dataclass
from typing import Callable

log = logging.getLogger(__name__)


@dataclass
class Job:
    name: str  # unique; errors appear in source_log as "job:<name>"
    every: float  # seconds between the end of one run and the start of the next
    run: Callable[[], None]
    delay: float = 5  # seconds before the first run


class Scheduler:
    def __init__(self, db, jobs, now):
        if len({j.name for j in jobs}) != len(jobs):
            raise ValueError("Two background jobs share a name")
        self.db, self.jobs, self.now = db, jobs, now
        self._stop, self._threads = threading.Event(), []

    def start(self):
        self._stop = threading.Event()
        self._threads = [threading.Thread(target=self._loop, args=(j, self._stop), name=f"job:{j.name}", daemon=True)
                         for j in self.jobs]
        for t in self._threads:
            t.start()

    def stop(self):
        self._stop.set()
        for t in self._threads:
            t.join(timeout=5)

    def _loop(self, job, stop):
        wait = job.delay
        while not stop.wait(wait):
            self.run_once(job)
            wait = job.every

    def run_once(self, job):
        try:
            try:
                job.run()
                error = None
            except Exception as e:
                log.exception("Background job %s failed", job.name)
                error = f"{type(e).__name__}: {e}"
            self.db.log_source(f"job:{job.name}", self.now().isoformat(timespec="seconds"), error)
        except Exception:  # the log itself failed (locked or full disk): keep the loop alive
            log.exception("Could not record the run of %s", job.name)

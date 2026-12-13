"""
Thread pool for mission execution.

Each mission occupies one worker thread for its whole lifetime, so once all
workers are busy a newly started mission silently waits in the executor queue.
MissionThreadPool counts running and waiting work so the API can tell the user
a mission is queued instead of reporting it as running.
"""
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict

logger = logging.getLogger(__name__)


class MissionThreadPool(ThreadPoolExecutor):
    """ThreadPoolExecutor that tracks how many submitted jobs are running or waiting."""

    def __init__(self, max_workers: int):
        super().__init__(max_workers=max_workers, thread_name_prefix="mission-worker")
        self.max_workers = max_workers
        self._counter_lock = threading.Lock()
        self._running = 0
        self._waiting = 0

    def submit(self, fn, /, *args, **kwargs):
        with self._counter_lock:
            self._waiting += 1

        def run():
            with self._counter_lock:
                self._waiting -= 1
                self._running += 1
            try:
                return fn(*args, **kwargs)
            finally:
                with self._counter_lock:
                    self._running -= 1

        try:
            future = super().submit(run)
        except BaseException:
            with self._counter_lock:
                self._waiting -= 1
            raise

        def on_done(fut):
            # A job cancelled before it started never ran run(), so release its slot here
            if fut.cancelled():
                with self._counter_lock:
                    self._waiting -= 1

        future.add_done_callback(on_done)
        return future

    @property
    def running_count(self) -> int:
        with self._counter_lock:
            return self._running

    @property
    def waiting_count(self) -> int:
        with self._counter_lock:
            return self._waiting

    def is_saturated(self) -> bool:
        """True if a newly submitted job would have to wait for a free worker."""
        with self._counter_lock:
            return self._running + self._waiting >= self.max_workers

    def stats(self) -> Dict[str, Any]:
        with self._counter_lock:
            return {"max_workers": self.max_workers, "running": self._running, "waiting": self._waiting}

    def shutdown_bounded(self, timeout: float) -> bool:
        """
        Stop accepting work, cancel jobs that have not started and wait at most
        `timeout` seconds for running jobs. Returns True if everything finished.
        """
        self.shutdown(wait=False, cancel_futures=True)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.running_count == 0:
                return True
            time.sleep(0.2)
        remaining = self.running_count
        if remaining:
            logger.warning(f"{remaining} mission thread(s) still running after {timeout:.0f}s shutdown timeout")
        return remaining == 0

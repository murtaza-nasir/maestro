"""
Small in-process rate limiter for the login and registration endpoints.

Dependency-free sliding window: each key keeps the timestamps of its recent events.
It is per-process (state is lost on restart and not shared between workers), which is
enough to stop online password guessing against a single self-hosted instance.
"""

import ipaddress
import threading
import time
from collections import defaultdict, deque
from typing import Optional


class SlidingWindowLimiter:
    def __init__(self, max_events: int, window_seconds: float):
        self.max_events = max_events
        self.window_seconds = window_seconds
        self._events = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque:
        events = self._events[key]
        cutoff = now - self.window_seconds
        while events and events[0] <= cutoff:
            events.popleft()
        return events

    def retry_after(self, key: str, now: Optional[float] = None) -> int:
        """Seconds until ``key`` may try again; 0 if it is not limited."""
        now = time.monotonic() if now is None else now
        with self._lock:
            events = self._prune(key, now)
            if len(events) < self.max_events:
                if not events:
                    # Keep the dict from growing without bound
                    self._events.pop(key, None)
                return 0
            return max(1, int(events[0] + self.window_seconds - now) + 1)

    def hit(self, key: str, now: Optional[float] = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            self._prune(key, now).append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)


# 10 failed logins per IP+username in 5 minutes; a looser cap per IP stops username spraying.
login_failures_by_user = SlidingWindowLimiter(max_events=10, window_seconds=300)
login_failures_by_ip = SlidingWindowLimiter(max_events=50, window_seconds=300)
# 10 registration attempts per IP in 5 minutes.
register_attempts_by_ip = SlidingWindowLimiter(max_events=10, window_seconds=300)


def client_ip(request) -> str:
    """
    Best-effort client address. X-Real-IP / X-Forwarded-For are only trusted when the
    direct peer is a private/loopback address (i.e. the bundled nginx or another local
    reverse proxy); otherwise a client could pick its own rate-limit bucket.
    """
    peer = request.client.host if request.client else ""
    try:
        peer_is_proxy = ipaddress.ip_address(peer).is_private or ipaddress.ip_address(peer).is_loopback
    except ValueError:
        peer_is_proxy = False
    if peer_is_proxy:
        forwarded = request.headers.get("x-real-ip") or request.headers.get("x-forwarded-for", "").split(",")[0]
        forwarded = forwarded.strip()
        if forwarded:
            return forwarded
    return peer or "unknown"

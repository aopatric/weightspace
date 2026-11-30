"""in-memory sliding-window rate limiter for weightspace API routes."""

from __future__ import annotations

import collections
import threading
import time

MAX_TRACKED_KEYS = 10_000


class SlidingWindowLimiter:
    """thread-safe per-key sliding-window rate limiter with bounded memory."""

    def __init__(self, max_requests: int, window_seconds: float) -> None:
        """initializes the limiter with request budget and window duration."""
        if max_requests < 1:
            raise ValueError(
                f"max_requests must be at least 1, got {max_requests}."
            )
        if window_seconds <= 0:
            raise ValueError(
                f"window_seconds must be positive, got {window_seconds}."
            )
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._lock = threading.Lock()
        self._events: dict[str, collections.deque[float]] = {}

    def allow(self, key: str, now: float | None = None) -> bool:
        """records an attempt for key and returns True if within budget.

        Args:
            key: caller identifier (such as client IP or user_id).
            now: optional monotonic timestamp in seconds (injectable for tests).

        Returns:
            True if the request is allowed, False if the limit is exceeded.
        """
        ts = time.monotonic() if now is None else now
        cutoff = ts - self._window_seconds

        with self._lock:
            if (
                len(self._events) >= MAX_TRACKED_KEYS
                and key not in self._events
            ):
                self._prune_expired(cutoff)
                if len(self._events) >= MAX_TRACKED_KEYS:
                    # evict oldest key to keep memory strictly bounded.
                    oldest = next(iter(self._events))
                    del self._events[oldest]

            bucket = self._events.get(key)
            if bucket is None:
                bucket = collections.deque()
                self._events[key] = bucket

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= self._max_requests:
                return False

            bucket.append(ts)
            return True

    def _prune_expired(self, cutoff: float) -> None:
        stale_keys = [
            k for k, q in self._events.items() if not q or q[-1] <= cutoff
        ]
        for k in stale_keys:
            del self._events[k]

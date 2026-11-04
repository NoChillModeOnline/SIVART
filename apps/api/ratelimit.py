"""In-process sliding-window rate limits for the owner API."""

import time
from collections import deque
from collections.abc import Callable

MAX_TRACKED_KEYS = 1_024


class SlidingWindowLimiter:
    """At most `limit` recorded hits per key in any `window_seconds`.

    `retry_after` only checks and `record` only counts, so callers decide what spends budget
    (every request, or only failed logins).

    ponytail: counters live in this process, so they reset on restart and are not shared between
    workers. SIVART runs one owner on one uvicorn process; move them to a shared store if that
    changes.
    Past `max_keys` clients the oldest-tracked one is forgotten, which bounds memory; that is
    fine for one owner on localhost but would let a swarm of spoofed clients reset its own count.
    """

    def __init__(
        self,
        *,
        limit: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = MAX_TRACKED_KEYS,
    ) -> None:
        self._limit = limit
        self._window = window_seconds
        self._clock = clock
        self._max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}

    @property
    def tracked_keys(self) -> int:
        return len(self._hits)

    def retry_after(self, key: str) -> float | None:
        """Seconds until `key` may act again, or None if it has budget now."""
        hits = self._live(key)
        if hits is None or len(hits) < self._limit:
            return None
        return hits[len(hits) - self._limit] + self._window - self._clock()

    def record(self, key: str) -> None:
        hits = self._live(key)
        if hits is None:
            self._make_room()
            hits = self._hits[key] = deque()
        hits.append(self._clock())

    def _live(self, key: str) -> deque[float] | None:
        hits = self._hits.get(key)
        if hits is None:
            return None
        cutoff = self._clock() - self._window
        while hits and hits[0] <= cutoff:
            hits.popleft()
        if not hits:
            del self._hits[key]
            return None
        return hits

    def _make_room(self) -> None:
        if len(self._hits) < self._max_keys:
            return
        for key in list(self._hits):
            self._live(key)  # drops keys whose hits have all expired
        while len(self._hits) >= self._max_keys:
            del self._hits[next(iter(self._hits))]

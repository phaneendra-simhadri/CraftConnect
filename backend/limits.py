"""Counts requests per minute, in this process's memory."""

import threading
import time


class RateLimiter:
    def __init__(self):
        self._lock = threading.Lock()
        self._minute = 0
        self._counts: dict[str, int] = {}

    def allow(self, visitor: str, per_visitor: int, total: int) -> bool:
        with self._lock:
            minute = int(time.time() // 60)
            if minute != self._minute:
                self._minute, self._counts = minute, {}
            # A visitor over their own limit does not use up everybody's.
            for key, limit in ((f"visitor:{visitor}", per_visitor), ("total", total)):
                if limit and self._counts.get(key, 0) >= limit:
                    return False
                self._counts[key] = self._counts.get(key, 0) + 1
            return True

"""Bounded sliding-window rate limiter for authentication attempts."""

import math
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from threading import Lock


class AuthRateLimiter:
    def __init__(
        self,
        max_attempts: int,
        window_seconds: int,
        *,
        max_clients: int = 4096,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if min(max_attempts, window_seconds, max_clients) < 1:
            raise ValueError("Rate limit bounds must be positive.")
        self._max_attempts = max_attempts
        self._window = window_seconds
        self._max_clients = max_clients
        self._clock = clock
        self._attempts: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = Lock()

    def check(self, key: str) -> int | None:
        """Record an allowed attempt or return the number of seconds to retry."""
        with self._lock:
            now = self._clock()
            cutoff = now - self._window
            while self._attempts:
                oldest_key, oldest_attempts = next(iter(self._attempts.items()))
                if oldest_attempts[-1] > cutoff:
                    break
                del self._attempts[oldest_key]

            attempts = self._attempts.get(key)
            if attempts is None:
                if len(self._attempts) >= self._max_clients:
                    # Preserve in-window history when an untracked address arrives.
                    retry_at = next(iter(self._attempts.values()))[-1] + self._window
                    return max(1, math.ceil(retry_at - now))
                attempts = self._attempts[key] = deque()
            while attempts and attempts[0] <= cutoff:
                attempts.popleft()
            if len(attempts) >= self._max_attempts:
                return max(1, math.ceil(attempts[0] + self._window - now))
            attempts.append(now)
            self._attempts.move_to_end(key)
            return None

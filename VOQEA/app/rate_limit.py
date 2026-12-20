import asyncio
import time
from collections import deque


class InMemoryRateLimiter:
    def __init__(self, window_seconds: float = 60.0) -> None:
        self._window_seconds = window_seconds
        self._requests: dict[int, deque[float]] = {}
        self._lock = asyncio.Lock()

    async def allow(self, user_id: int, limit: int) -> bool:
        now = time.monotonic()
        cutoff = now - self._window_seconds
        async with self._lock:
            requests = self._requests.setdefault(user_id, deque())
            while requests and requests[0] <= cutoff:
                requests.popleft()
            if len(requests) >= limit:
                return False
            requests.append(now)
            return True

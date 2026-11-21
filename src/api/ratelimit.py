"""
Sliding-window rate limiting, kept in this process's memory.

Known limitation (say this in an interview): the counters live in one process. If you run
several API instances, each keeps its own counts, so the effective limit is multiplied by the
number of instances. The fix at that point is to move the counters to Redis. One instance is
fine for this project.
"""
import time
from collections import deque
from collections.abc import Callable

from fastapi import Depends, HTTPException, Request, status

from src.api.config import settings
from src.auth.deps import get_current_user
from src.db.models import User


class SlidingWindowLimiter:
    """Allow at most `max_requests` per `window_seconds` for each key."""

    def __init__(
        self,
        max_requests: int,
        window_seconds: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}

    def check(self, key: str) -> float | None:
        """Record a request. Returns None if allowed, or the seconds to wait if blocked."""
        now = self._clock()
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] >= self.window_seconds:
            hits.popleft()

        if len(hits) >= self.max_requests:
            return self.window_seconds - (now - hits[0])  # when the oldest hit leaves the window

        hits.append(now)
        self._prune(now)
        return None

    def _prune(self, now: float) -> None:
        """Forget keys that have gone quiet, so the dict can't grow forever."""
        if len(self._hits) < 10_000:
            return
        stale = [k for k, h in self._hits.items() if not h or now - h[-1] >= self.window_seconds]
        for k in stale:
            del self._hits[k]

    def reset(self) -> None:
        self._hits.clear()


chat_limiter = SlidingWindowLimiter(settings.rate_limit_chat_per_minute)
login_limiter = SlidingWindowLimiter(settings.rate_limit_login_per_minute)


def _too_many(retry_after: float) -> HTTPException:
    seconds = max(1, round(retry_after))
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=f"Too many requests. Try again in {seconds} seconds.",
        headers={"Retry-After": str(seconds)},
    )


async def limit_chat(user: User = Depends(get_current_user)) -> None:
    """Per USER, not per IP: every /chat call costs LLM tokens and flight-API quota."""
    retry_after = chat_limiter.check(str(user.id))
    if retry_after is not None:
        raise _too_many(retry_after)


def limit_login(request: Request, email: str) -> None:
    """
    Per IP + email. Keying on the email as well means that if the app sits behind a proxy
    and every request shows the proxy's IP, one person's failed logins can't lock out
    everybody else; they only slow down guessing at one particular account.
    """
    ip = request.client.host if request.client else "unknown"
    retry_after = login_limiter.check(f"{ip}|{email.lower()}")
    if retry_after is not None:
        raise _too_many(retry_after)

"""A tiny in-process cache with expiry, used so repeated weather questions don't burn API quota."""
import copy
import functools
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any


class TTLCache:
    """Key -> value store where each entry expires after `ttl_seconds`. Oldest entries are evicted first."""

    def __init__(
        self,
        ttl_seconds: float,
        max_size: int = 256,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.ttl_seconds = ttl_seconds
        self.max_size = max_size
        self._clock = clock  # injectable so tests can move time without sleeping
        self._data: OrderedDict[Any, tuple[float, Any]] = OrderedDict()

    def get(self, key: Any) -> Any | None:
        item = self._data.get(key)
        if item is None:
            return None
        expires_at, value = item
        if self._clock() >= expires_at:
            del self._data[key]
            return None
        return copy.deepcopy(value)  # callers may mutate their copy without corrupting the cache

    def set(self, key: Any, value: Any) -> None:
        self._data[key] = (self._clock() + self.ttl_seconds, copy.deepcopy(value))
        self._data.move_to_end(key)
        while len(self._data) > self.max_size:
            self._data.popitem(last=False)

    def clear(self) -> None:
        self._data.clear()

    def __len__(self) -> int:
        return len(self._data)


def cache_successful(cache: TTLCache, key_fn: Callable[..., Any]):
    """
    Decorator for async tool methods that return a dict with a "success" flag.

    Only SUCCESSFUL results are cached: an upstream error or a typo'd city name must not
    be remembered, or one bad moment would stick for the whole TTL.
    """

    def decorator(func):
        @functools.wraps(func)
        async def wrapper(self, *args, **kwargs):
            key = key_fn(*args, **kwargs)
            hit = cache.get(key)
            if hit is not None:
                return hit
            result = await func(self, *args, **kwargs)
            if isinstance(result, dict) and result.get("success"):
                cache.set(key, result)
            return result

        return wrapper

    return decorator

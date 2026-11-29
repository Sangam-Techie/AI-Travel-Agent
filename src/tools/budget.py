"""A small per-day counter that protects a metered API quota."""
from collections.abc import Callable
from datetime import UTC, date, datetime


class DailyBudget:
    """
    Allows at most `limit()` spends per UTC day; the count starts again at midnight UTC.

    The counter lives in this process's memory, so it resets when the server restarts and each
    server instance keeps its own count. A limit of 0 or less means "no cap".
    """

    def __init__(
        self,
        limit: Callable[[], int],
        today: Callable[[], date] = lambda: datetime.now(UTC).date(),
    ):
        self._limit = limit
        self._today = today  # injectable so tests can change the day without waiting
        self._day = today()
        self._spent = 0

    def _roll_over(self) -> None:
        if self._today() != self._day:
            self._day = self._today()
            self._spent = 0

    def try_spend(self) -> bool:
        """Use one unit. Returns False, spending nothing, when today's allowance is used up."""
        self._roll_over()
        limit = self._limit()
        if limit > 0 and self._spent >= limit:
            return False
        self._spent += 1
        return True

    def reset(self) -> None:
        self._day = self._today()
        self._spent = 0

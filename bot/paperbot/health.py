"""Exchange failures (T07): growing pauses, one event when data stops and one when it comes back."""

from datetime import datetime, timedelta

from paperbot.journal import Event

FIRST_PAUSE = timedelta(seconds=2)
LONGEST_PAUSE = timedelta(seconds=60)


class ExchangeHealth:
    def __init__(self) -> None:
        self.failing_since: datetime | None = None
        self.failures = 0
        self.last_detail = ""

    @property
    def pause(self) -> timedelta:
        """How long to wait before the next request: 2, 4, 8 ... seconds, at most 60."""
        if self.failures == 0:
            return timedelta(0)
        # The power stops growing once the pause is at its longest: 2 * 2**5 = 64 s > 60 s.
        doublings = min(self.failures - 1, 5)
        return min(FIRST_PAUSE * int(2**doublings), LONGEST_PAUSE)

    def failure(self, now: datetime, detail: str) -> list[Event]:
        self.failures += 1
        self.last_detail = detail
        if self.failing_since is not None:
            return []
        self.failing_since = now
        return [
            Event(
                "exchange_unavailable",
                "Market data is not coming in. The bot keeps trying with growing pauses "
                "and does not start new cycles meanwhile.",
                {"detail": detail, "since": now.isoformat()},
            )
        ]

    def success(self, now: datetime) -> list[Event]:
        if self.failing_since is None:
            return []
        since, failures = self.failing_since, self.failures
        self.failing_since, self.failures = None, 0
        return [
            Event(
                "exchange_recovered",
                f"Market data is back after {_duration(now - since)}.",
                {"since": since.isoformat(), "failed_requests": str(failures)},
            )
        ]


def _duration(delta: timedelta) -> str:
    seconds = int(delta.total_seconds())
    if seconds < 120:
        return f"{seconds} seconds"
    return f"{seconds // 60} minutes"

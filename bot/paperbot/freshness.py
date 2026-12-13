"""Is the market data recent enough to act on (T08)? Limits and reasons are in docs/contract.md."""

from dataclasses import dataclass
from datetime import datetime, timedelta

# The order book is read every 2 seconds and carries the exchange's own time.
BOOK_MAX_AGE = timedelta(seconds=10)
# Candles are read every 10 seconds: three missed reads in a row mean the data is stale.
CANDLES_MAX_AGE = timedelta(seconds=30)
# The newest 1-minute candle must be the current or the previous minute.
NEWEST_CANDLE_MAX_AGE = timedelta(minutes=2)


@dataclass(frozen=True)
class Freshness:
    problems: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.problems


def check_freshness(
    now: datetime,
    book_time: datetime | None,
    candles_received_at: datetime | None,
    newest_candle_open: datetime | None,
) -> Freshness:
    problems = []
    if book_time is None:
        problems.append("no order book received yet")
    elif now - book_time > BOOK_MAX_AGE:
        problems.append(f"the order book is {_seconds(now - book_time)} old (limit {_seconds(BOOK_MAX_AGE)})")
    if candles_received_at is None or newest_candle_open is None:
        problems.append("no 1-minute candles received yet")
    elif now - candles_received_at > CANDLES_MAX_AGE:
        problems.append(
            f"1-minute candles were last received {_seconds(now - candles_received_at)} ago "
            f"(limit {_seconds(CANDLES_MAX_AGE)})"
        )
    elif now - newest_candle_open > NEWEST_CANDLE_MAX_AGE:
        problems.append(f"the newest 1-minute candle started {_seconds(now - newest_candle_open)} ago")
    return Freshness(tuple(problems))


def _seconds(delta: timedelta) -> str:
    return f"{int(delta.total_seconds())} s"

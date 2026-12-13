"""Writes admin/tests/Fixtures/verify.json: rows the engine writes, for the PHPUnit test of paper:verify.

The prices are short, hand-written stories, one per account, so that every kind of fill appears:

- replay: a cycle closed by take-profit, then one closed by stop-loss after a gap down; funding from candles;
- stress: a cycle liquidated in a crash;
- live: order 0 through two ask levels, grid fills by the book and by a 1-minute candle, oracle funding,
  take-profit through two bid levels, then a second cycle still open with one grid fill.

Run: docker compose run --rm -T bot-tests python -m tests.make_verify_fixture > admin/tests/Fixtures/verify.json
"""

import json
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from paperbot import replay
from paperbot.dataset import Dataset
from paperbot.exchange import AssetInfo, Book, BookLevel, Candle, FundingRate
from paperbot.freshness import Freshness
from paperbot.live import LiveSession
from paperbot.params import StrategyParams
from paperbot.store import MemoryStore
from paperbot.strategy import Market
from paperbot.trader import Trader
from tests.common import HYPE

TABLES = (
    "candles",
    "cycles",
    "orders",
    "fills",
    "funding_payments",
    "ledger_entries",
    "equity_points",
    "decisions",
    "engine_state",
)
T0 = datetime(2026, 12, 1, tzinfo=UTC)
STEP = timedelta(minutes=15)
PARAMS = StrategyParams()
D = Decimal


def candles(rows: list[tuple[str, str, str, str]]) -> list[Candle]:
    return [
        Candle(T0 + STEP * i, T0 + STEP * (i + 1) - timedelta(milliseconds=1), D(o), D(h), D(lo), D(c), D(1))
        for i, (o, h, lo, c) in enumerate(rows)
    ]


def hourly_funding(count: int, rate: str) -> list[FundingRate]:
    return [FundingRate(T0 + timedelta(hours=h), D(rate)) for h in range(count)]


def replay_account(store: MemoryStore) -> None:
    rows = [
        ("100", "100", "100", "100"),
        ("100", "100.2", "97", "98"),  # two grid orders fill
        ("98", "98.5", "97.5", "98"),
        ("98", "99.9", "98", "99.5"),  # take-profit
        ("99.5", "99.6", "99.4", "99.5"),  # cycle 2 starts at 99.5 plus slippage
        ("99.5", "99.5", "80", "81"),
        ("81", "82", "80", "81"),
        ("55", "56", "54", "55"),  # gap below the stop-loss
        ("55", "56", "54", "55"),
    ]
    params = replace(PARAMS, stop_loss=D("0.4"))
    replay.run(Dataset("HYPE", "15m", T0, 2, 10, candles(rows), hourly_funding(3, "0.0000125")), "replay", params,
               D("10000"), store)  # fmt: skip


def stress_account(store: MemoryStore) -> None:
    rows = [
        ("100", "100", "100", "100"),
        ("100", "100", "64", "64"),
        ("64", "64", "30", "35"),
        ("35", "36", "35", "36"),
    ]
    params = replace(PARAMS, deposit_fraction=D("0.2"), max_grid_to_capital=D("2"))
    data = Dataset("HYPE", "15m", T0, 2, 10, candles(rows), hourly_funding(1, "-0.0001"))
    replay.run(data, "stress", params, D("10000"), store)


def live_account(store: MemoryStore) -> None:
    trader = Trader("live", store, D("10000"), HYPE)
    session = LiveSession(trader)
    asset = AssetInfo("HYPE", listed=True, size_decimals=2, max_leverage=10, oracle_price=None, funding_rate=None)
    start = T0 + timedelta(minutes=5, seconds=12)

    def step(seconds: int, asks: list[tuple[str, str]], bids: list[tuple[str, str]], minutes: list[Candle]) -> None:
        now = start + timedelta(seconds=seconds)
        book = Book(now, tuple(BookLevel(D(p), D(s)) for p, s in bids), tuple(BookLevel(D(p), D(s)) for p, s in asks))
        market = Market("HYPE", asset, HYPE, book.asks[0].price, Freshness(()))
        session.step(now, PARAMS, market, book, minutes, lambda: minutes)

    def minute(at: datetime, low: str) -> Candle:
        begin = at.replace(second=0, microsecond=0)
        return Candle(begin, begin + timedelta(seconds=59.999), D("100"), D("100"), D(low), D("99.5"), D(1))

    step(0, [("100", "1"), ("100.1", "50")], [("99.9", "50")], [])
    step(70, [("99.4", "50")], [("99.3", "50")], [])  # grid order 2 by the book
    step(130, [("99", "50")], [("98.9", "50")], [minute(start + timedelta(seconds=120), "97.5")])  # order 3 by candle
    trader.mark(start + timedelta(seconds=140), D("98.9"))
    trader.pay_funding(T0 + timedelta(hours=1), D("0.00002"), D("98.95"), "oracle")
    step(3600, [("99.7", "50")], [("99.6", "3"), ("99.5", "50")], [])  # take-profit through two bid levels
    step(3602, [("99.6", "50")], [("99.5", "50")], [])  # cycle 2
    step(3700, [("98.8", "50")], [("98.7", "50")], [])  # its grid order 2
    trader.mark(start + timedelta(seconds=3710), D("98.7"))


def plain(value: Any) -> Any:
    """As MySQL gives it to PHP: numbers and times as text, JSON columns as text."""
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S.") + f"{value.microsecond // 1000:03d}"
    if isinstance(value, dict | list):
        return json.dumps(value)
    return value


def main() -> None:
    store = MemoryStore()
    replay_account(store)
    stress_account(store)
    live_account(store)
    fixture = {table: [{k: plain(v) for k, v in row.items()} for row in store.rows(table)] for table in TABLES}
    json.dump(fixture, sys.stdout, indent=1)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()

"""The live engine (tests 60-78, b, d): restarts, catching up, commands, emergency stop, drawdown, memory.

The exchange is a fake one: a test moves the price, and the fake answers the order book, 1-minute and 1-hour
candles and funding rates from that price path. Time is a frozen clock that a test moves.
"""

import tracemalloc
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from paperbot import dataset
from paperbot.clock import FixedClock
from paperbot.engine import Engine, SecondCopy
from paperbot.exchange import AssetInfo, Book, BookLevel, Candle, ExchangeUnavailable, FundingRate, TradingRules
from paperbot.hyperliquid import rules_for
from paperbot.params import StrategyParams
from paperbot.store import MemoryStore
from paperbot.strategy import NOT_STARTED
from paperbot.trader import Trader

T0 = datetime(2026, 12, 13, 20, 0, 30, tzinfo=UTC)
RATE = Decimal("0.0000125")
DEEP = Decimal(100000)
SECOND = timedelta(seconds=1)
MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)
DATA = Path(__file__).parent.parent / "data" / "hype-15m.json"


def d(value: str | int) -> Decimal:
    return Decimal(value)


class FakeMarket:
    """An exchange whose price follows what the test sets; candles and funding are made from that path."""

    def __init__(self, clock: FixedClock, price: str = "100") -> None:
        self.clock = clock
        self.times: list[datetime] = [T0 - timedelta(days=10)]
        self.prices: list[Decimal] = [d(price)]
        self.down = False
        self.candles_down = False
        self.bid_size = DEEP
        self.listed = True
        self.max_leverage = 10
        # The exchange keeps 1-minute candles only from here (it keeps the last 5000).
        self.minutes_from: datetime | None = None

    # The test moves the market

    def set(self, price: str | Decimal) -> None:
        now = self.clock.now()
        while self.times and self.times[-1] > now:
            self.times.pop()
            self.prices.pop()
        self.times.append(now)
        self.prices.append(d(price) if isinstance(price, str) else price)

    def set_at(self, moment: datetime, price: Decimal) -> None:
        assert moment >= self.times[-1]
        self.times.append(moment)
        self.prices.append(price)

    def price_at(self, moment: datetime) -> Decimal:
        return self.prices[bisect_right(self.times, moment) - 1]

    # MarketData

    def asset_info(self, coin: str) -> AssetInfo | None:
        self._request("meta")
        now = self.clock.now()
        return AssetInfo(coin, self.listed, 2, self.max_leverage, self.price_at(now), RATE)

    def trading_rules(self, asset: AssetInfo) -> TradingRules:
        return rules_for(asset)

    def book(self, coin: str) -> Book:
        self._request("book")
        now = self.clock.now()
        price = self.price_at(now)
        return Book(now, (BookLevel(price, self.bid_size),), (BookLevel(price, DEEP),))

    def candles(self, coin: str, interval: str, start: datetime, end: datetime) -> list[Candle]:
        self._request(f"candles {interval}")
        if self.candles_down:
            raise ExchangeUnavailable("candleSnapshot: 502")
        now = self.clock.now()
        length = MINUTE if interval == "1m" else HOUR
        first = start.replace(second=0, microsecond=0)
        if interval == "1h":
            first = first.replace(minute=0)
        elif self.minutes_from is not None:
            first = max(first, self.minutes_from)
        found = []
        moment = first
        while moment <= min(end, now):
            found.append(self._candle(moment, min(moment + length - timedelta(milliseconds=1), now)))
            moment += length
        return found

    def funding_history(self, coin: str, start: datetime, end: datetime) -> list[FundingRate]:
        self._request("funding")
        now = self.clock.now()
        hour = start.replace(minute=0, second=0, microsecond=0)
        rates = []
        while hour <= min(end, now):
            time = hour + timedelta(milliseconds=29)
            if start <= time <= min(end, now):
                rates.append(FundingRate(time, RATE))
            hour += HOUR
        return rates

    def _request(self, what: str) -> None:
        if self.down:
            raise ExchangeUnavailable(f"{what}: connection refused")

    def _candle(self, start: datetime, last: datetime) -> Candle:
        first = bisect_right(self.times, start)
        after = bisect_right(self.times, last)
        prices = [self.price_at(start), *self.prices[first:after]]
        close_time = start + (MINUTE if last - start < MINUTE else HOUR) - timedelta(milliseconds=1)
        return Candle(start, close_time, prices[0], max(prices), min(prices), prices[-1], d(1))


def new_store(params: StrategyParams | None = None, capital: str = "10000") -> MemoryStore:
    store = MemoryStore()
    store.insert("accounts", {"code": "live", "start_capital": d(capital)})
    store.insert("settings", asdict(params or StrategyParams()))
    store.commit()
    return store


class Bot:
    """The engine on an in-memory database, a fake exchange and a frozen clock."""

    def __init__(self, store: MemoryStore | None = None, params: StrategyParams | None = None) -> None:
        self.clock = FixedClock(T0)
        self.store = store or new_store(params)
        self.market = FakeMarket(self.clock)
        self.engine = Engine(self.store, self.market, self.clock)
        self.engine.start()

    @property
    def trader(self) -> Trader:
        assert self.engine.trader is not None
        return self.engine.trader

    def tick(self, count: int = 1, every: timedelta = 2 * SECOND) -> None:
        for _ in range(count):
            self.engine.tick()
            self.clock.advance(every)

    def run(self, span: timedelta, every: timedelta = 30 * SECOND) -> None:
        end = self.clock.now() + span
        while self.clock.now() < end:
            self.tick(every=every)

    def at(self, price: str | Decimal, ticks: int = 1) -> None:
        self.market.set(price)
        self.tick(ticks)

    def crash(self, down: timedelta = timedelta(0)) -> None:
        """The process dies: what was not committed is lost, the lock goes with the connection."""
        self.store.rollback()
        self.store.locks.clear()
        self.clock.advance(down)
        self.engine = Engine(self.store, self.market, self.clock)
        self.engine.start()

    def command(self, name: str) -> int:
        row = {"command": name, "requested_by": "admin@example.com", "status": "requested"}
        command_id = self.store.insert("bot_commands", row | {"requested_at": self.clock.now()})
        self.store.commit()
        return command_id

    def rows(self, table: str, **match: Any) -> list[dict[str, Any]]:
        return self.store.rows(table, **match)

    def state(self) -> dict[str, Any]:
        return self.rows("engine_state")[0]

    def actions(self) -> list[str]:
        return [row["action"] for row in self.rows("decisions")]

    def started(self) -> Bot:
        self.tick()
        assert self.trader.cycle is not None
        return self


def until(bot: Bot, moment: datetime) -> None:
    """Ticks every 30 s, then every second, until just before the moment."""
    bot.run(moment - MINUTE - bot.clock.now())
    while bot.clock.now() < moment:
        bot.tick(every=SECOND)
    assert bot.clock.now() == moment


def levels(bot: Bot) -> list[Decimal]:
    cycle = bot.trader.cycle
    assert cycle is not None
    return [order.price for order in cycle.open_orders]


def cash_from_ledger(bot: Bot) -> Decimal:
    return d(10000) + sum((row["amount"] for row in bot.rows("ledger_entries")), Decimal(0))


# Restarts (T02, T03, T04)


def test_t02_60_a_restart_mid_cycle_restores_position_average_and_the_remaining_orders() -> None:
    bot = Bot().started()
    bot.at(levels(bot)[1] - d("0.01"))
    before = bot.trader.cycle
    assert before is not None and before.filled_levels == 3

    bot.crash(down=10 * SECOND)
    bot.tick()

    after = bot.trader.cycle
    assert after is not None
    assert (after.id, after.position, after.take_profit_price) == (before.id, before.position, before.take_profit_price)
    assert [(o.level, o.price, o.size) for o in after.open_orders] == [
        (o.level, o.price, o.size) for o in before.open_orders
    ]
    assert bot.trader.cash == before_cash(bot) == cash_from_ledger(bot)
    assert len(bot.rows("fills")) == 3

    bot.at(after.take_profit_price + 1, ticks=2)
    assert bot.trader.cycle is not None and bot.trader.cycle.number == 2
    closed = bot.rows("cycles", number=1)[0]
    assert closed["close_reason"] == "take_profit"


def before_cash(bot: Bot) -> Decimal:
    return bot.trader.cash


def test_t03_61_a_crash_between_a_fill_and_its_commit_gives_no_second_entry_and_no_double_fill() -> None:
    bot = Bot().started()
    level = levels(bot)[0]
    bot.market.set(level - d("0.01"))
    # The fill is written, then the process dies before the commit.
    bot.engine._poll(bot.clock.now())
    bot.engine._trade(bot.clock.now())
    assert len(bot.store.tables["fills"]) == 2

    bot.crash(down=5 * SECOND)
    assert len(bot.rows("fills")) == 1
    bot.tick(3)

    assert [row["level"] for row in bot.rows("fills", side="buy")] == [0, 1]
    assert len(bot.rows("ledger_entries", kind="fee")) == 2
    assert bot.trader.cash == cash_from_ledger(bot)


def test_t03_61_an_error_in_the_middle_of_a_pass_is_rolled_back_and_the_state_read_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bot = Bot().started()
    real = Trader.observe
    calls = {"count": 0}

    def fails_once(self: Trader, at: datetime, price: Decimal) -> None:
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("disk full")
        real(self, at, price)

    monkeypatch.setattr(Trader, "observe", fails_once)
    bot.at(levels(bot)[0] - d("0.01"))

    # The fill of that pass was rolled back; the next pass fills the level once.
    assert len(bot.rows("fills")) == 1
    errors = bot.rows("events", type="engine_error")
    assert len(errors) == 1 and "disk full" in errors[0]["message"]
    bot.tick(3)
    assert [row["level"] for row in bot.rows("fills", side="buy")] == [0, 1]
    assert bot.trader.cash == cash_from_ledger(bot)
    assert len(bot.rows("events", type="engine_error")) == 1


def test_t04_62_a_second_copy_is_refused() -> None:
    bot = Bot()
    with pytest.raises(SecondCopy):
        Engine(bot.store, bot.market, bot.clock).start()


# After downtime (T05, T06)


def downtime(bot: Bot, span: timedelta, path: list[tuple[timedelta, Decimal]]) -> datetime:
    """The bot is not running for `span`; meanwhile the price goes along `path` (offsets from now)."""
    bot.store.locks.clear()
    start = bot.clock.now()
    for offset, price in path:
        bot.market.set_at(start + offset, price)
    bot.clock.advance(span)
    bot.engine = Engine(bot.store, bot.market, bot.clock)
    bot.engine.start()
    return start


def test_t05_63_after_hours_down_passed_levels_fill_by_1_minute_candles_and_take_profit_only_at_the_current_price() -> (
    None
):
    bot = Bot().started()
    first, second = levels(bot)[:2]
    take_profit = bot.trader.cycle.take_profit_price if bot.trader.cycle else d(0)
    start = downtime(
        bot,
        3 * HOUR,
        [
            (timedelta(minutes=20), second - d("0.01")),
            (timedelta(minutes=21), d(100)),
            # Far above any take-profit while the bot was down.
            (timedelta(minutes=50), take_profit * 2),
            (timedelta(minutes=170), first + d("0.01")),
        ],
    )
    bot.tick()

    cycle = bot.trader.cycle
    assert cycle is not None and cycle.number == 1, "no take-profit after the fact"
    fills = bot.rows("fills", side="buy")
    assert [row["trigger"] for row in fills] == ["book", "candle_1m", "candle_1m"]
    assert fills[1]["filled_at"] == start.replace(second=0) + timedelta(minutes=20, seconds=59.999)
    assert cycle.take_profit_price > first + d("0.01")
    caught_up = bot.rows("decisions", action="caught_up")
    assert len(caught_up) == 1
    assert "2 grid orders filled from 1-minute candles" in caught_up[0]["reason"]
    assert "take-profit is checked only at the current price" in caught_up[0]["reason"]

    # Take-profit at the current price, now.
    bot.at(cycle.take_profit_price + d("0.5"))
    sale = bot.rows("fills", side="sell")[0]
    assert sale["price"] == cycle.take_profit_price + d("0.5")
    assert sale["filled_at"] == bot.clock.now() - 2 * SECOND


def test_funding_is_paid_once_for_every_hour_of_the_downtime_with_a_position() -> None:
    bot = Bot().started()
    downtime(bot, 3 * HOUR, [])
    bot.tick(5)
    payments = bot.rows("funding_payments")
    assert [row["funding_time"].hour for row in payments] == [21, 22, 23]
    assert {row["price_source"] for row in payments} == {"candle_close"}
    assert len({row["cycle_id"] for row in payments}) == 1


def test_the_hour_just_before_a_long_downtime_is_paid_too() -> None:
    bot = Bot().started()
    hour = T0.replace(minute=0, second=0) + HOUR
    # Down 10 seconds after the hour: its rate was not read yet.
    until(bot, hour + 10 * SECOND)
    assert bot.rows("funding_payments") == []
    downtime(bot, 3 * HOUR, [])
    bot.tick(3)
    payments = bot.rows("funding_payments")
    assert [row["funding_time"].hour for row in payments] == [21, 22, 23, 0]
    assert {row["price_source"] for row in payments} == {"candle_close"}


def test_a_stop_reached_while_down_is_not_executed_at_that_price_but_at_the_current_one() -> None:
    params = StrategyParams(stop_loss=d("0.4"))
    bot = Bot(params=params).started()
    cycle = bot.trader.cycle
    assert cycle is not None and cycle.stop_price is not None
    stop = cycle.stop_price
    downtime(bot, 2 * HOUR, [(timedelta(minutes=30), stop - 1), (timedelta(minutes=31), d(80))])
    bot.tick()

    sale = bot.rows("fills", side="sell")[0]
    assert sale["price"] == d(80), "sold at the current price, not at the stop price"
    assert bot.rows("cycles")[0]["close_reason"] == "stop_loss"
    caught_up = bot.rows("decisions", action="caught_up")[0]["reason"]
    assert f"stop-loss {stop} was reached" in caught_up
    assert "sold at the current price" in caught_up


def test_t06_64_downtime_longer_than_the_1_minute_history_stops_and_asks_a_person() -> None:
    bot = Bot().started()
    first = levels(bot)[0]
    start = bot.clock.now()
    bot.market.minutes_from = (start + timedelta(hours=10)).replace(second=0)
    downtime(bot, 4 * timedelta(days=1), [(timedelta(minutes=5), first - 1)])
    bot.tick(3)

    assert bot.trader.hold is not None and bot.trader.hold[0] == "downtime"
    assert len(bot.rows("fills")) == 1, "nothing filled"
    assert bot.rows("funding_payments") == []
    assert len(bot.rows("events", type="downtime")) == 1
    assert bot.actions().count("downtime") == 1
    waits = [row for row in bot.rows("decisions") if row["reason"].startswith("nothing done: waiting for a person")]
    assert len(waits) == 1
    assert bot.state()["hold_reason"] == "downtime"

    # A restart keeps waiting.
    bot.crash(down=10 * SECOND)
    bot.tick(2)
    assert bot.trader.hold is not None and bot.trader.hold[0] == "downtime"
    assert len(bot.rows("fills")) == 1


def test_t06_65_after_resume_levels_fill_from_the_candles_there_are_funding_covers_all_hours_and_the_gap_is_named() -> (
    None
):
    bot = Bot().started()
    second = levels(bot)[1]
    start = bot.clock.now()
    bot.market.minutes_from = (start + timedelta(hours=10)).replace(second=0)
    downtime(
        bot,
        timedelta(days=4),
        [(timedelta(minutes=5), d(50)), (timedelta(minutes=6), d(100)), (timedelta(hours=20), second - d("0.01"))],
    )
    bot.tick(2)
    assert bot.trader.hold is not None
    command = bot.command("resume")
    bot.tick(2)

    assert bot.rows("bot_commands", id=command)[0]["status"] == "done"
    assert bot.trader.hold is None
    # The fall to 50 is in the time without 1-minute data: those levels are not filled. The one at hour 20 is.
    assert [row["level"] for row in bot.rows("fills", side="buy")] == [0, 1, 2]
    payments = bot.rows("funding_payments")
    assert len(payments) == 4 * 24
    assert len({row["funding_time"].replace(minute=0, second=0, microsecond=0) for row in payments}) == 96
    assert {row["interval"] for row in bot.rows("candles")} == {"1m", "1h"}
    caught_up = bot.rows("decisions", action="caught_up")[0]["reason"]
    assert "no 1-minute data from Dec 13 20:00 to Dec 14 06:00 UTC" in caught_up
    assert "funding paid for 96 hours" in caught_up


def test_without_a_position_a_long_downtime_needs_no_person() -> None:
    bot = Bot()
    bot.market.listed = False
    bot.tick()
    assert bot.trader.cycle is None
    bot.market.minutes_from = (bot.clock.now() + timedelta(hours=10)).replace(second=0)
    bot.market.listed = True
    downtime(bot, timedelta(days=4), [])
    bot.tick()
    assert bot.trader.hold is None
    assert bot.trader.cycle is not None


def test_without_fresh_candles_before_take_profit_nothing_closes_and_the_next_step_tries_again() -> None:
    bot = Bot().started()
    cycle = bot.trader.cycle
    assert cycle is not None
    bot.tick(4)
    bot.market.set(cycle.take_profit_price + 1)
    bot.market.candles_down = True
    bot.tick(every=SECOND)
    assert bot.rows("fills", side="sell") == []
    assert bot.rows("cycles")[0]["status"] == "open"
    assert [row["type"] for row in bot.rows("events") if row["type"].startswith("exchange")] == ["exchange_unavailable"]

    bot.market.candles_down = False
    bot.tick(5)
    assert bot.rows("cycles")[0]["close_reason"] == "take_profit"
    assert len(bot.rows("fills", side="sell")) == 1


# Heartbeat and commands (T17, T18)


def test_66_the_heartbeat_is_written_at_least_every_5_seconds_also_while_the_exchange_is_down() -> None:
    bot = Bot()
    beats = []
    for second in range(100):
        bot.market.down = 10 <= second < 30
        bot.tick(every=SECOND)
        beats.append(bot.state()["heartbeat_at"])
    assert max(later - earlier for earlier, later in zip(beats, beats[1:], strict=False)) <= 5 * SECOND
    assert bot.state()["exchange_ok"] is True
    assert [row["type"] for row in bot.rows("events") if row["type"].startswith("exchange")] == [
        "exchange_unavailable",
        "exchange_recovered",
    ]


def test_t18_67_commands_are_read_every_second_each_runs_once_and_is_marked() -> None:
    bot = Bot().started()
    pause = bot.command("pause")
    bot.tick(every=SECOND)
    row = bot.rows("bot_commands", id=pause)[0]
    assert row["status"] == "done"
    assert row["result"].startswith("paused: no new cycle starts until Resume")
    assert row["handled_at"] is not None
    bot.tick(5, every=SECOND)
    assert bot.actions().count("paused") == 1

    unknown = bot.command("sell_everything")
    bot.tick(every=SECOND)
    assert bot.rows("bot_commands", id=unknown)[0]["status"] == "refused"


def test_68_pause_lets_the_cycle_finish_and_starts_no_new_one_also_after_a_restart() -> None:
    bot = Bot().started()
    cycle = bot.trader.cycle
    assert cycle is not None
    bot.command("pause")
    bot.tick()
    bot.at(cycle.take_profit_price + 1, ticks=3)
    assert bot.rows("cycles")[0]["close_reason"] == "take_profit"
    assert bot.trader.cycle is None
    bot.engine.stop()
    assert bot.state()["status"] == "paused"
    bot.crash(down=MINUTE)
    bot.tick(3)
    assert bot.trader.cycle is None
    assert [r["reason"] for r in bot.rows("decisions")].count("cycle not started: paused by a person") <= 2

    bot.command("resume")
    bot.tick(2)
    assert bot.trader.cycle is not None and bot.trader.cycle.number == 2


def test_t10_t13_t21_69_resume_starts_no_cycle_while_the_cause_remains() -> None:
    bot = Bot()
    bot.command("pause")
    bot.tick()
    bot.market.listed = False
    bot.command("resume")
    bot.tick(3)
    assert bot.trader.cycle is None
    assert any("no longer listed" in row["reason"] for row in bot.rows("decisions", action=NOT_STARTED))

    bot.market.listed = True
    bot.market.max_leverage = 5
    bot.tick(61, every=SECOND)
    assert bot.trader.cycle is None
    reasons = [row["reason"] for row in bot.rows("decisions", action=NOT_STARTED)]
    assert any("leverage" in reason for reason in reasons)

    bot.market.max_leverage = 10
    bot.tick(61, every=SECOND)
    assert bot.trader.cycle is not None


def test_t13_t21_a_refusal_that_needs_a_person_is_announced_once() -> None:
    bot = Bot().started()
    bot.market.max_leverage = 5
    bot.command("emergency_stop")
    bot.tick()
    bot.command("resume")
    bot.tick(130, every=SECOND)

    alerts = bot.rows("events", type="cycle_refused")
    assert [row["message"] for row in alerts] == [
        "Cycle not started: the exchange now allows at most 5x leverage for HYPE, the strategy needs 10x."
    ]

    bot.market.max_leverage = 10
    bot.market.listed = False
    bot.tick(61, every=SECOND)
    assert len(bot.rows("events", type="cycle_refused")) == 2


def test_a_refusal_that_passes_by_itself_is_not_announced() -> None:
    bot = Bot().started()
    bot.command("pause")
    cycle = bot.trader.cycle
    assert cycle is not None and cycle.take_profit_price is not None
    bot.at(cycle.take_profit_price + d("0.01"))
    bot.tick(5)
    assert bot.trader.cycle is None
    assert bot.rows("decisions", action=NOT_STARTED)
    assert bot.rows("events", type="cycle_refused") == []


# Emergency stop (T14)


def test_t14_70_emergency_stop_cancels_the_grid_closes_at_market_and_forbids_new_cycles() -> None:
    bot = Bot().started()
    bot.at(levels(bot)[0] - d("0.01"))
    command = bot.command("emergency_stop")
    bot.tick()

    assert bot.rows("bot_commands", id=command)[0]["status"] == "done"
    cycle = bot.rows("cycles")[0]
    assert (cycle["status"], cycle["close_reason"]) == ("closed", "emergency_stop")
    cancelled = bot.rows("orders", status="cancelled")
    assert len(cancelled) == 10
    assert {row["status_reason"] for row in cancelled} == {"emergency stop"}
    sale = bot.rows("fills", side="sell")[0]
    assert sale["trigger"] == "book"
    assert "a person asked for it" in bot.rows("decisions", action="emergency_stop")[-1]["reason"]
    bot.tick(10)
    assert bot.trader.cycle is None
    assert bot.state()["hold_reason"] == "emergency_stop"


def test_t14_71_emergency_stop_survives_a_restart_and_only_resume_lifts_it() -> None:
    bot = Bot().started()
    bot.market.bid_size = d("0.1")
    bot.command("emergency_stop")
    bot.tick()
    assert bot.state()["close_pending"] is True

    bot.crash(down=30 * SECOND)
    bot.tick()
    assert bot.trader.closing == ("emergency_stop", None)
    assert bot.trader.cycle is not None
    refused = bot.command("resume")
    bot.tick()
    assert bot.rows("bot_commands", id=refused)[0]["status"] == "refused"

    bot.market.bid_size = DEEP
    bot.tick()
    assert bot.trader.cycle is None
    bot.crash(down=30 * SECOND)
    bot.tick(3)
    assert bot.trader.cycle is None and bot.state()["hold_reason"] == "emergency_stop"

    bot.command("resume")
    bot.tick(2)
    assert bot.trader.cycle is not None and bot.trader.cycle.number == 2


def test_t14_72_a_second_emergency_stop_changes_nothing() -> None:
    bot = Bot().started()
    bot.command("emergency_stop")
    second = bot.command("emergency_stop")
    bot.tick()
    assert bot.rows("bot_commands", id=second)[0]["result"] == "already stopped: nothing changed"
    assert len(bot.rows("events", type="emergency_stop")) == 1
    # One decision for the stop, one for the sale.
    assert bot.actions().count("emergency_stop") == 2
    assert len(bot.rows("fills", side="sell")) == 1


def test_73_with_the_exchange_down_the_grid_is_cancelled_at_once_and_the_sale_retried_until_it_works() -> None:
    bot = Bot().started()
    bot.market.down = True
    bot.command("emergency_stop")
    bot.tick()

    assert len(bot.rows("orders", status="cancelled")) == 11
    assert bot.state()["close_pending"] is True
    assert bot.state()["hold_reason"] == "emergency_stop"
    assert bot.rows("cycles")[0]["status"] == "open"
    bot.tick(10)
    assert bot.rows("fills", side="sell") == []

    bot.market.down = False
    bot.market.bid_size = d("0.1")
    bot.tick(70)
    assert bot.rows("cycles")[0]["status"] == "open"
    assert bot.actions().count("close_refused") == 1
    bot.market.bid_size = DEEP
    bot.tick()
    assert bot.rows("cycles")[0]["close_reason"] == "emergency_stop"
    assert bot.state()["close_pending"] is False


# Drawdown (T19) and stop-loss (T20)


def fall(bot: Bot, to: int, step: int = 2) -> None:
    price = 100
    while price > to:
        price -= step
        bot.at(d(price), ticks=2)


def test_t19_74_75_one_event_per_threshold_and_from_30_percent_no_new_cycle_while_the_position_stays() -> None:
    bot = Bot().started()
    fall(bot, 44)
    bot.at(d(44), ticks=30)

    events = bot.rows("events", type="drawdown")
    assert [row["message"].split(":")[0] for row in events] == [
        "Drawdown reached 10%",
        "Drawdown reached 20%",
        "Drawdown reached 30%",
    ]
    assert bot.state()["hold_reason"] == "drawdown"
    cycle = bot.trader.cycle
    assert cycle is not None and cycle.number == 1, "the position stays"

    bot.at(cycle.take_profit_price + 1, ticks=5)
    assert bot.rows("cycles")[0]["close_reason"] == "take_profit"
    assert bot.trader.cycle is None


def test_76_after_resume_lifts_the_block_thresholds_count_from_equity_at_that_moment() -> None:
    bot = Bot().started()
    fall(bot, 44)
    assert bot.trader.hold is not None and bot.trader.hold[0] == "drawdown"
    bot.command("resume")
    bot.tick()
    base = bot.state()["drawdown_base"]
    assert base == bot.trader.equity(d(44))

    # A little lower: under 10% from the new base, no event.
    bot.at(d(42), ticks=3)
    assert len(bot.rows("events", type="drawdown")) == 3
    price = 42
    while bot.trader.equity(d(price)) > base * d("0.9"):
        price -= 1
    bot.at(d(price), ticks=3)
    events = bot.rows("events", type="drawdown")
    assert len(events) == 4 and events[-1]["message"].startswith("Drawdown reached 10%")


def test_t20_77_stop_loss_closes_through_the_book_records_the_loss_and_the_next_cycle_waits_for_a_person() -> None:
    bot = Bot(params=StrategyParams(stop_loss=d("0.4"))).started()
    cycle = bot.trader.cycle
    assert cycle is not None and cycle.stop_price is not None
    fall(bot, int(cycle.stop_price) - 1)
    bot.tick(5)

    closed = bot.rows("cycles")[0]
    assert closed["close_reason"] == "stop_loss" and closed["result"] < 0
    sale = bot.rows("fills", side="sell")[0]
    assert sale["trigger"] == "book"
    assert bot.trader.cycle is None
    assert bot.state()["hold_reason"] == "stop_loss"
    bot.command("resume")
    bot.tick(2)
    assert bot.trader.cycle is not None


# Funding goes to the cycle that held the position at the hour


def test_funding_goes_to_the_cycle_open_at_the_hour_even_if_it_closed_before_the_payment() -> None:
    bot = Bot().started()
    cycle = bot.trader.cycle
    assert cycle is not None
    hour = T0.replace(minute=0, second=0) + HOUR
    until(bot, hour - 2 * SECOND)
    bot.clock.advance(4 * SECOND)
    bot.at(cycle.take_profit_price + 1)
    assert bot.rows("cycles", number=1)[0]["status"] == "closed"
    bot.run(10 * MINUTE)

    payments = [row for row in bot.rows("funding_payments") if row["funding_time"] >= hour]
    assert len(payments) == 1 and payments[0]["cycle_id"] == cycle.id
    row = bot.rows("cycles", number=1)[0]
    total = sum((p["amount"] for p in bot.rows("funding_payments", cycle_id=cycle.id)), Decimal(0))
    assert row["funding"] == total
    trade = bot.rows("ledger_entries", kind="trade_result", cycle_id=cycle.id)[0]["amount"]
    fees = sum((f["fee"] for f in bot.rows("fills", cycle_id=cycle.id)), Decimal(0))
    assert row["result"] == trade - fees + total


def test_funding_is_paid_once_per_hour_across_a_restart_with_the_oracle_price_and_only_with_a_position() -> None:
    bot = Bot()
    bot.market.listed = False
    bot.run(30 * MINUTE)
    assert bot.rows("funding_payments") == []
    bot.market.listed = True
    bot.run(2 * MINUTE)
    assert bot.trader.cycle is not None
    hour = T0.replace(minute=0, second=0) + HOUR
    until(bot, hour - 10 * SECOND)
    # Restart 10 seconds after the hour, before its payment.
    bot.crash(down=20 * SECOND)
    bot.run(2 * HOUR)

    payments = bot.rows("funding_payments")
    hours = [row["funding_time"].replace(minute=0, second=0, microsecond=0) for row in payments]
    assert len(hours) == len(set(hours)) == 2
    assert {row["price_source"] for row in payments} == {"oracle"}


# Memory


class ForgetfulStore(MemoryStore):
    """Keeps only what a long run needs: the state and the open cycle. Journal rows are counted, not kept."""

    KEEP = ("accounts", "settings", "engine_state", "bot_commands", "cycles", "orders")

    def __init__(self) -> None:
        super().__init__()
        self.ids = 0

    def insert(self, table: str, row: dict[str, Any]) -> int:
        if table in self.KEEP:
            return super().insert(table, row)
        self.ids += 1
        return self.ids

    def update(self, table: str, row_id: int, changes: dict[str, Any]) -> None:
        if any(row["id"] == row_id for row in self.tables.get(table, [])):
            super().update(table, row_id, changes)
        if table == "cycles" and changes.get("status") == "closed":
            self.tables["cycles"] = [row for row in self.tables["cycles"] if row["id"] != row_id]
            self.tables["orders"] = [row for row in self.tables["orders"] if row["cycle_id"] != row_id]

    def commit(self) -> None:
        self.commits += 1


def saved_prices() -> Iterator[Decimal]:
    for candle in dataset.load(DATA).candles:
        yield from (candle.open, candle.low, candle.high, candle.close)


def test_78_memory_does_not_grow_over_a_long_run_on_saved_data() -> None:
    """The saved 15-minute prices, four points per candle, ticks every 75 s. After 4 days (funding remembers 3),
    another 4 days may add no more than one open grid's worth: a leak of anything per cycle would be bigger."""
    store = ForgetfulStore()
    store.insert("accounts", {"code": "live", "start_capital": d(10000)})
    store.insert("settings", asdict(StrategyParams()))
    bot = Bot(store=store)
    prices = saved_prices()

    def run(hours: int) -> None:
        for _ in range(hours * 16):
            bot.market.set(next(prices))
            bot.tick(3, every=75 * SECOND)
            bot.market.times, bot.market.prices = bot.market.times[-200:], bot.market.prices[-200:]

    # Traced from the start: whatever a bounded list or set holds was allocated while tracing, so its turnover
    # does not look like growth.
    tracemalloc.start()
    run(96)
    first = tracemalloc.get_traced_memory()[0]
    started = bot.trader.cycles_started
    run(96)
    growth = tracemalloc.get_traced_memory()[0] - first
    tracemalloc.stop()
    assert bot.trader.cycles_started - started > 10, "the run must open and close many cycles"
    assert growth < 20_000, f"memory grew by {growth} bytes over 96 hours"

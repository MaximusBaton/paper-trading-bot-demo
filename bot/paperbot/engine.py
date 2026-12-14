"""The live engine: the long-running process of the live account (docs/contract.md, "Live engine").

One pass of the loop (`tick`) does what is due: commands every second, the order book every 2 s, 1-minute candles
every 10 s, exchange metadata every 60 s, funding after each full hour, an equity point every minute; the state row
with the heartbeat on every pass. Everything a pass writes is one transaction. After any error it is rolled back
and the state is read again from the database (T03): the bot never goes on with what memory says.
"""

import copy
import sys
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from paperbot.clock import Clock, from_ms, to_ms
from paperbot.db import connection_lost
from paperbot.exchange import AssetInfo, Book, Candle, ExchangeError, ExchangeUnavailable, MarketData, TradingRules
from paperbot.freshness import NEWEST_CANDLE_MAX_AGE, check_freshness
from paperbot.health import ExchangeHealth
from paperbot.hyperliquid import rules_for
from paperbot.journal import Decision, Event
from paperbot.live import LiveSession
from paperbot.params import StrategyParams
from paperbot.store import Store
from paperbot.strategy import Market
from paperbot.trader import Trader

ACCOUNT = "live"
LOCK_NAME = "paperbot-live"
EVERY = {
    "commands": timedelta(seconds=1),
    "book": timedelta(seconds=2),
    "candles": timedelta(seconds=10),
    "meta": timedelta(seconds=60),
    "equity": timedelta(seconds=60),
    "funding": timedelta(seconds=60),
}
# The regular candle read covers the last few minutes; a longer gap is caught up separately (T05).
RECENT = timedelta(minutes=5)
GAP = NEWEST_CANDLE_MAX_AGE
# Funding of an hour is read this long after it, with the oracle price of the first metadata read after the hour;
# without that oracle price after 5 minutes, the close of the candle before the hour is used.
FUNDING_DELAY = timedelta(seconds=30)
ORACLE_WAIT = timedelta(minutes=5)
# Metadata is read every 60 s: a later read is not "the first read after the hour".
ORACLE_LATEST = timedelta(minutes=2)
TICK_SECONDS = 1.0
MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)
# Holds under which the bot goes on after a gap with the data the exchange still has (T06): a person's Resume,
# or an emergency stop (the position is sold anyway).
GAP_ACCEPTED = ("gap_accepted", "emergency_stop")

type Exchange = ExchangeUnavailable | ExchangeError


class SecondCopy(Exception):
    """Another engine holds the live account (T04)."""


class Engine:
    def __init__(self, store: Store, market: MarketData, clock: Clock, coin: str = "HYPE") -> None:
        self.store = store
        self.market = market
        self.clock = clock
        self.coin = coin
        self.health = ExchangeHealth()
        self.retry_at: datetime | None = None
        self.last: dict[str, datetime] = {}
        # Market data, as last read. Not state: after a restart it is read again.
        self.asset: AssetInfo | None = None
        self.rules: TradingRules | None = None
        self.book: Book | None = None
        self.new_book = False
        self.candles: list[Candle] = []
        self.candles_at: datetime | None = None
        self.oracle: dict[datetime, Decimal] = {}
        self.last_error: str | None = None
        self.trader: Trader | None = None
        self.session: LiveSession | None = None
        self.processed_until: datetime | None = None
        self.start_capital = Decimal(0)

    # Start and stop

    def start(self) -> None:
        if not self.store.lock(LOCK_NAME):
            raise SecondCopy("another engine is already running the live account")
        self.start_capital = self.store.rows("accounts", code=ACCOUNT, order="code")[0]["start_capital"]
        self.restore()
        print("Live paper trading started. Real orders: none, ever.", flush=True)

    def restore(self) -> None:
        """The state as the database has it (T02, T03)."""
        states = self.store.rows("engine_state", account=ACCOUNT, order="account")
        self.processed_until = states[0]["processed_until"] if states else None
        rules = self.rules or self._stored_rules()
        if rules is None:
            # Nothing traded yet and no exchange data: wait for the first metadata.
            self.trader, self.session = None, None
            return
        self.trader = Trader.restore(ACCOUNT, self.store, self.start_capital, rules)
        self.trader.keeps_summary = False
        self.session = LiveSession(self.trader)

    def stop(self) -> None:
        """A clean stop: the state says so; the lock goes with the connection. A pause stays a pause."""
        now = self._now()
        paused = self.trader is not None and self.trader.paused
        self._save_state(now, status=None if paused else "stopped")
        self.store.commit()

    def run(self, should_stop: Callable[[], bool], sleep: Callable[[float], None] = time.sleep) -> None:
        self.start()
        while not should_stop():
            began = time.monotonic()
            try:
                self.tick()
            except Exception as error:
                if not connection_lost(error):
                    raise
                self._reconnect(sleep)
            sleep(max(0.0, TICK_SECONDS - (time.monotonic() - began)))
        self.stop()

    def _reconnect(self, sleep: Callable[[float], None]) -> None:
        """MySQL went away (g): wait, connect again, take the lock again, read the state again."""
        reconnect: Callable[[], None] | None = getattr(self.store, "reconnect", None)
        if reconnect is None:
            raise RuntimeError("the store cannot reconnect")
        pause = 1.0
        while True:
            try:
                reconnect()
                if not self.store.lock(LOCK_NAME):
                    raise SecondCopy("another engine took the live account while MySQL was away")
                self.restore()
                print("MySQL is back: state read again", file=sys.stderr)
                return
            except Exception as error:
                if not connection_lost(error):
                    raise
                print(f"MySQL is not reachable, next try in {pause:.0f} s", file=sys.stderr)
                sleep(pause)
                pause = min(pause * 2, 30.0)

    # One pass

    def tick(self) -> None:
        now = self._now()
        # The exchange's health is remembered in memory: it goes back with a rollback, or an event would be lost.
        health = copy.copy(self.health)
        try:
            self._poll(now)
            self._commands(now)
            self._trade(now)
            self._save_state(now)
            self.store.commit()
            self.last_error = None
        except Exception as error:
            if connection_lost(error):
                raise
            # An error mid-pass: nothing of this pass is kept, and the state is read from the database again,
            # not taken from memory.
            self.store.rollback()
            self.health = health
            self.restore()
            if isinstance(error, ExchangeUnavailable | ExchangeError):
                self._exchange_failed(now, error)
            else:
                self._engine_error(now, error)
            self._save_state(now)
            self.store.commit()

    def _now(self) -> datetime:
        return from_ms(to_ms(self.clock.now()))

    def _due(self, what: str, now: datetime) -> bool:
        last = self.last.get(what)
        if last is not None and now - last < EVERY[what]:
            return False
        self.last[what] = now
        return True

    # Market data

    def _poll(self, now: datetime) -> None:
        self.new_book = False
        if self.retry_at is not None and now < self.retry_at:
            return
        try:
            if self.asset is None or self._due("meta", now):
                self._read_meta(now)
            if self._due("book", now):
                self.book = self.market.book(self.coin)
                self.new_book = True
            if self._due("candles", now):
                self.candles = self._read_candles(now - RECENT, now)
                self.candles_at = now
        except (ExchangeUnavailable, ExchangeError) as error:
            self._exchange_failed(now, error)
            return
        self.retry_at = None
        for event in self.health.success(now):
            self._notify(now, event)

    def _read_meta(self, now: datetime) -> None:
        asset = self.market.asset_info(self.coin)
        self.asset = asset
        if asset is None:
            return
        self.rules = rules_for(asset)
        hour = _hour(now)
        if asset.oracle_price is not None and hour not in self.oracle and now - hour <= ORACLE_LATEST:
            # The first oracle price read after the full hour: the price funding of that hour uses.
            self.oracle = {h: p for h, p in self.oracle.items() if h > hour - timedelta(hours=3)}
            self.oracle[hour] = asset.oracle_price
        if self.trader is None:
            self.restore()
        else:
            self.trader.rules = self.rules

    def _read_candles(self, start: datetime, now: datetime) -> list[Candle]:
        """1-minute candles; the closed ones are stored (docs/contract.md, "candles")."""
        candles = self.market.candles(self.coin, "1m", start, now)
        self._store_candles([candle for candle in candles if candle.close_time < now], "1m")
        return candles

    def _store_candles(self, candles: list[Candle], interval: str) -> None:
        rows = [
            {
                "account": ACCOUNT,
                "interval": interval,
                "open_time": c.open_time,
                "close_time": c.close_time,
                "open": c.open,
                "high": c.high,
                "low": c.low,
                "close": c.close,
                "volume": c.volume,
            }
            for c in candles
        ]
        self.store.insert_new("candles", rows, key=("account", "interval", "open_time"))

    def _exchange_failed(self, now: datetime, error: Exchange) -> None:
        for event in self.health.failure(now, str(error)):
            self._notify(now, event)
        self.retry_at = now + self.health.pause

    # Commands (T18)

    def _commands(self, now: datetime) -> None:
        trader = self.trader
        if trader is None or not self._due("commands", now):
            return
        for command in self.store.rows("bot_commands", status="requested"):
            done, result = self._command(now, trader, command["command"], command["requested_by"])
            self.store.update(
                "bot_commands",
                command["id"],
                {"status": "done" if done else "refused", "result": result, "handled_at": now},
            )

    def _command(self, now: datetime, trader: Trader, command: str, who: str) -> tuple[bool, str]:
        if command == "pause":
            return True, trader.pause(now)
        if command == "emergency_stop":
            # Also during a downtime hold: the position is sold, after catching up with the data there is.
            return True, trader.emergency_stop(now, who)
        if command == "resume":
            if trader.hold is not None and trader.hold[0] in ("downtime", "gap_accepted"):
                text = "resumed: the bot catches up with the market data the exchange still has"
                trader.decide(now, Decision("resumed", f"{text}; it waited because {trader.hold[1]}"))
                # Stored with the state, so a restart before the catch-up does not ask again.
                trader.hold = ("gap_accepted", trader.hold[1])
                trader.last_refusal = None
                return True, text
            bid = self.book.bids[0].price if self.book is not None and self.book.bids else None
            return trader.resume(now, bid)
        return False, f"unknown command {command}"

    # Trading

    def _trade(self, now: datetime) -> None:
        trader, session, book = self.trader, self.session, self.book
        if trader is None or session is None or book is None or not self.new_book:
            return
        newest = self.candles[-1].open_time if self.candles else None
        freshness = check_freshness(now, book.time, self.candles_at, newest)
        # T06: until a person decides, the time without data stays unhandled: nothing moves on, nothing is paid.
        waiting = trader.hold is not None and trader.hold[0] == "downtime"
        if freshness.ok and not waiting and self._gap(now) and not self._catch_up(now, trader, session):
            return
        settings = self.store.rows("settings", id=1)
        params = StrategyParams.from_row(settings[0])
        entry = book.asks[0].price if book.asks else Decimal(0)
        market = Market(self.coin, self.asset, self.rules, entry, freshness)
        session.step(now, params, market, book, self.candles, lambda: self._read_candles(now - RECENT, now))
        if not freshness.ok or waiting:
            return
        self.processed_until = now
        self._funding(now, trader)
        if self._due("equity", now) and book.bids:
            trader.mark(now, book.bids[0].price)

    def _gap(self, now: datetime) -> bool:
        return self.processed_until is not None and now - self.processed_until > GAP

    def _catch_up(self, now: datetime, trader: Trader, session: LiveSession) -> bool:
        """After a restart or a long exchange failure (T05, T06). False: wait for a person."""
        start = self.processed_until
        assert start is not None
        accepted = trader.hold is not None and trader.hold[0] in GAP_ACCEPTED
        candles = [c for c in self.market.candles(self.coin, "1m", _minute(start), now) if c.close_time < now]
        missing_until = None
        hourly: list[Candle] = []
        if not candles or candles[0].open_time > _minute(start):
            missing_until = candles[0].open_time if candles else now
            # Without a position nothing could have filled meanwhile: there is nothing for a person to decide.
            if trader.cycle is not None and not accepted:
                self._downtime_hold(now, trader, start, missing_until)
                return False
            hourly = self.market.candles(self.coin, "1h", _hour(start) - timedelta(hours=1), missing_until)
        # From the hour before the gap: its funding may not have been paid yet when the data stopped.
        since = _hour(start) - timedelta(hours=1)
        rates = [rate for rate in self.market.funding_history(self.coin, since, now) if rate.time <= now]
        self._store_candles(candles, "1m")
        filled, paid, reached = session.catch_up(
            candles, rates, lambda moment: self._price_before(moment, candles, hourly)
        )
        reason = (
            f"no market data was handled from {start:%b %d, %Y %H:%M:%S} to {now:%H:%M:%S} UTC "
            f"(the bot was not running, or the exchange or MySQL did not answer): {filled} grid orders filled from "
            f"1-minute candles, funding paid for {paid} hours; take-profit is checked only at the current price"
        )
        if missing_until is not None:
            reason += f"; no 1-minute data from {start:%b %d %H:%M} to {missing_until:%b %d %H:%M} UTC"
        if reached is not None:
            reason += f"; {reached}: the position is sold at the current price, not at that price"
        trader.decide(now, Decision("caught_up", reason, {"from": start.isoformat(), "to": now.isoformat()}))
        if trader.hold is not None and trader.hold[0] == "gap_accepted":
            trader.hold = None
        self.processed_until = now
        return True

    def _downtime_hold(self, now: datetime, trader: Trader, start: datetime, data_from: datetime) -> None:
        words = (
            f"no market data since {start:%b %d, %Y %H:%M} UTC, and the exchange keeps 1-minute candles only from "
            f"{data_from:%b %d, %Y %H:%M} UTC: grid orders cannot be checked for the time between"
        )
        trader.hold = ("downtime", words)
        trader.decide(now, Decision("downtime", f"stopped: {words}. A person decides with Resume"))
        trader.notify(now, Event("downtime", f"The bot stopped trading: {words}. Resume lets it go on."))

    def _price_before(self, moment: datetime, minute: list[Candle], hourly: list[Candle]) -> Decimal | None:
        """Funding without an oracle price: the close of the candle that ended just before the funding time.
        A 1-minute candle where the exchange still has them, otherwise the 1-hour candle (stored for paper:verify;
        both end at the same moment, so at the same price)."""
        found = _last_before(moment, minute, MINUTE)
        if found is None:
            # Not among the candles read (the hour just before a gap): read the minutes before it.
            nearby = self.market.candles(self.coin, "1m", moment - 3 * MINUTE, moment)
            found = _last_before(moment, nearby, MINUTE)
        interval = "1m"
        if found is None:
            found, interval = _last_before(moment, hourly, HOUR), "1h"
        if found is None:
            return None
        self._store_candles([found], interval)
        return found.close

    def _funding(self, now: datetime, trader: Trader) -> None:
        """The rate of each full hour with a position, once the exchange has it. It is paid by the cycle that held
        the position at the hour, also when that cycle has closed since."""
        for hour in (_hour(now) - timedelta(hours=1), _hour(now)):
            # The rate's own time is a few milliseconds after the hour.
            held = trader.cycle_held_at(hour) or trader.cycle_held_at(hour + timedelta(seconds=1))
            if now < hour + FUNDING_DELAY or hour in trader.paid_funding or held is None:
                continue
            if hour not in self.oracle and now < hour + ORACLE_WAIT:
                continue
            if not self._due("funding", now):
                return
            for rate in self.market.funding_history(self.coin, hour, now):
                if _hour(rate.time) != hour:
                    continue
                if hour in self.oracle:
                    price, source = self.oracle[hour], "oracle"
                else:
                    found = self._price_before(rate.time, self.candles, [])
                    if found is None:
                        continue
                    price, source = found, "candle_close"
                trader.pay_funding(rate.time, rate.rate, price, source, booked_at=now)

    # Records

    def _save_state(self, now: datetime, status: str | None = None) -> None:
        row: dict[str, Any] = {"account": ACCOUNT, "status": "running"}
        if self.trader is not None:
            row = self.trader.state()
        if status is not None:
            row["status"] = status
        row |= {
            "heartbeat_at": now,
            "book_at": self.book.time if self.book else None,
            "candles_at": self.candles_at,
            "exchange_ok": self.health.failing_since is None,
            "processed_until": self.processed_until,
            "updated_at": now,
        }
        self.store.replace("engine_state", row)

    def _notify(self, now: datetime, event: Event) -> None:
        if self.trader is not None:
            self.trader.notify(now, event)
        else:
            self.store.insert(
                "events",
                {
                    "account": ACCOUNT,
                    "type": event.type,
                    "message": event.message,
                    "data": event.details or None,
                    "occurred_at": now,
                },
            )

    def _engine_error(self, now: datetime, error: Exception) -> None:
        text = f"{type(error).__name__}: {error}"
        print(f"{now.isoformat()} error, pass rolled back: {text}", file=sys.stderr)
        if text != self.last_error:
            self._notify(
                now, Event("engine_error", f"An error stopped one pass of the bot; nothing of it was kept: {text}")
            )
            self.last_error = text

    def _stored_rules(self) -> TradingRules | None:
        cycles = self.store.rows("cycles", account=ACCOUNT, order="number", descending=True, limit=1)
        if not cycles or not cycles[0].get("rules"):
            return None
        rules = cycles[0]["rules"]
        return TradingRules(
            size_decimals=int(rules["size_decimals"]),
            price_significant_figures=int(rules["price_significant_figures"]),
            price_max_decimals=int(rules["price_max_decimals"]),
            min_order_value=Decimal(rules["min_order_value"]),
            maintenance_margin_rate=Decimal(rules["maintenance_margin_rate"]),
        )


def _last_before(moment: datetime, candles: list[Candle], length: timedelta) -> Candle | None:
    """The candle that ended just before the moment, if it is among these."""
    before = [c for c in candles if c.close_time < moment]
    if before and moment - before[-1].close_time < length:
        return before[-1]
    return None


def _hour(moment: datetime) -> datetime:
    return moment.replace(minute=0, second=0, microsecond=0)


def _minute(moment: datetime) -> datetime:
    return moment.replace(second=0, microsecond=0)

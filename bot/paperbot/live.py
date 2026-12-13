"""Live mode, one price update at a time: real order book and 1-minute candles, paper fills.

`LiveSession.step` is called with every new order book. The long-running loop around it, commands,
restarts and catching up after downtime are separate (docs/contract.md).
"""

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Any

from paperbot.clock import from_ms, to_ms
from paperbot.exchange import Book, BookLevel, Candle, FundingRate
from paperbot.grid import target_usdc
from paperbot.journal import Decision, Event
from paperbot.paper import (
    MarketFill,
    Refused,
    book_went_through,
    buy_with_budget,
    candle_counts_for,
    candle_went_through,
    sell_size,
)
from paperbot.params import StrategyParams
from paperbot.strategy import NOT_STARTED, STARTED, Market, check_new_cycle
from paperbot.trader import Fill, GridOrder, Trader

# Reasons for no new cycle that need a person: settings, the account, or the exchange's terms (T13, T21).
ALERTED_REFUSALS = {"settings", "no_capital", "not_listed", "leverage_limit", "grid_above_limit"}
WORDS = {"stop_loss": "stop-loss", "liquidation": "liquidation", "emergency_stop": "emergency stop"}


class LiveSession:
    def __init__(self, trader: Trader) -> None:
        self.trader = trader

    def step(
        self,
        now: datetime,
        params: StrategyParams,
        market: Market,
        book: Book,
        candles: list[Candle],
        fresh_candles: Callable[[], list[Candle]],
    ) -> None:
        """One order book: start a cycle, fill passed grid orders, close by stop, liquidation or take-profit."""
        now = from_ms(to_ms(now))
        trader = self.trader
        if not market.freshness.ok:
            # T08: on stale data nothing is filled or closed, and no cycle starts.
            trader.refuse_once(
                now,
                Decision(
                    "nothing_done",
                    f"nothing done: market data is stale: {'; '.join(market.freshness.problems)}",
                    {"problem": "stale_data"},
                ),
            )
            return
        if trader.hold is not None and trader.hold[0] == "downtime":
            # T06: the data gap is longer than the exchange keeps 1-minute candles. A person decides first.
            trader.refuse_once(
                now,
                Decision(
                    "nothing_done", f"nothing done: waiting for a person: {trader.hold[1]}", {"problem": "downtime"}
                ),
            )
            return
        if trader.cycle is None:
            self._start(now, params, market, book)
            return
        self._fill_passed(now, book, candles)
        self._observe(now, book, candles)
        if not self._forced_close(now, book, candles):
            self._take_profit(now, book, fresh_candles)

    def catch_up(
        self,
        candles: list[Candle],
        rates: list[FundingRate],
        price_before: Callable[[datetime], Decimal | None],
    ) -> tuple[int, int, str | None]:
        """After time without market data (T05), in time order: grid orders the 1-minute lows went through fill at
        their own prices, at the candle's close; funding for every hour with a position (price: the close of the
        candle before it). No take-profit after the fact. A stop-loss or liquidation price reached meanwhile is
        remembered and sold at the current price by the next step (d). Returns (fills, payments, what was reached)."""
        trader = self.trader
        filled = paid = 0
        reached = None
        timeline: list[tuple[datetime, Candle | FundingRate]] = [(c.close_time, c) for c in candles]
        timeline += [(rate.time, rate) for rate in rates]
        for _, item in sorted(timeline, key=lambda pair: pair[0]):
            if isinstance(item, FundingRate):
                price = price_before(item.time)
                if price is not None and trader.pay_funding(item.time, item.rate, price, "candle_close"):
                    paid += 1
                continue
            cycle = trader.cycle
            if cycle is None or trader.closing is not None or not candle_counts_for(cycle.started_at, item):
                continue
            for order in cycle.open_orders:
                if candle_went_through(order.price, item):
                    source = {
                        "type": "candle_1m",
                        "order_placed_at": cycle.started_at.isoformat(),
                        "candle": _candle_json(item),
                    }
                    reason = (
                        f"while no market data was handled, the low {item.low} of the {item.open_time:%H:%M} UTC "
                        "candle went below the order price"
                    )
                    fill = Fill(order.price, order.size, order.price * order.size, "candle_1m", source)
                    trader.fill_grid_order(item.close_time, order, fill, reason)
                    filled += 1
            trader.observe(item.close_time, item.low)
            for trigger, purpose in ((cycle.stop_price, "stop_loss"), (trader.liquidation_price(), "liquidation")):
                if trigger is not None and item.low <= trigger and trader.closing is None:
                    trader.closing = (purpose, trigger)
                    reached = f"{WORDS[purpose]} {trigger} was reached at {item.open_time:%H:%M} UTC"
        return filled, paid, reached

    def _start(self, now: datetime, params: StrategyParams, market: Market, book: Book) -> None:
        trader = self.trader
        if trader.paused:
            trader.refuse_once(
                now, Decision(NOT_STARTED, "cycle not started: paused by a person", {"problem": "paused"})
            )
            return
        if trader.hold is not None:
            trader.refuse_once(
                now,
                Decision(
                    NOT_STARTED,
                    f"cycle not started: waiting for a person to allow a new cycle ({trader.hold[1]})",
                    {"problem": "waiting_for_person"},
                ),
            )
            return
        decision = check_new_cycle(market, params, trader.cash)
        if decision.action != STARTED:
            if trader.refuse_once(now, decision) and (decision.details or {}).get("problem") in ALERTED_REFUSALS:
                # T13, T21: these causes do not pass by themselves, so the owner hears about them once.
                trader.notify(now, Event("cycle_refused", decision.reason[0].upper() + decision.reason[1:] + "."))
            return
        budget = target_usdc(params.grid_size(trader.cash), params)[0]
        bought = buy_with_budget(book, budget, trader.rules.size_decimals)
        if isinstance(bought, Refused):
            trader.refuse_once(now, Decision(NOT_STARTED, f"cycle not started: {bought.reason}", {"problem": "book"}))
            return
        if bought.notional < trader.rules.min_order_value:
            trader.refuse_once(
                now,
                Decision(
                    NOT_STARTED,
                    f"cycle not started: first order below minimum: the order book gives {bought.notional} USDC",
                    {"problem": "first_order_below_minimum"},
                ),
            )
            return
        source = _book_source(book, "asks", "order 0 bought from the best ask up within its share of the grid")
        trader.start_cycle(now, params, Fill(bought.price, bought.size, bought.notional, "book", source), decision)

    def _fill_passed(self, now: datetime, book: Book, candles: list[Candle]) -> bool:
        """Every grid order the market went through: by the order book or by a 1-minute low."""
        cycle = self.trader.cycle
        assert cycle is not None
        filled = False
        for order in cycle.open_orders:
            if book_went_through(order.price, book):
                ask = book.asks[0]
                source = {
                    "type": "book",
                    "time": book.time.isoformat(),
                    "best_ask": {"price": str(ask.price), "size": str(ask.size)},
                }
                self._fill(now, order, "book", source, f"the best ask {ask.price} is below the order price")
                filled = True
                continue
            for candle in candles:
                if candle_counts_for(cycle.started_at, candle) and candle_went_through(order.price, candle):
                    source = {
                        "type": "candle_1m",
                        "order_placed_at": cycle.started_at.isoformat(),
                        "candle": _candle_json(candle),
                    }
                    reason = (
                        f"the low {candle.low} of the {candle.open_time:%H:%M} UTC candle went below the order price"
                    )
                    self._fill(now, order, "candle_1m", source, reason)
                    filled = True
                    break
        return filled

    def _observe(self, now: datetime, book: Book, candles: list[Candle]) -> None:
        """The lowest price the position was held at since the last step: the best bid, or a 1-minute low."""
        cycle = self.trader.cycle
        assert cycle is not None
        prices = [book.bids[0].price] if book.bids else []
        prices += [candle.low for candle in candles if candle_counts_for(cycle.started_at, candle)]
        if prices:
            self.trader.observe(now, min(prices))

    def _fill(self, now: datetime, order: GridOrder, trigger: str, source: dict[str, Any], reason: str) -> None:
        fill = Fill(order.price, order.size, order.price * order.size, trigger, source)
        self.trader.fill_grid_order(now, order, fill, reason)

    def _forced_close(self, now: datetime, book: Book, candles: list[Candle]) -> bool:
        """Stop-loss or liquidation. True when the position must close, even if the book could not take it."""
        trader = self.trader
        cycle = trader.cycle
        assert cycle is not None
        if trader.closing is None:
            reached = [
                (trigger, purpose)
                for trigger, purpose in ((cycle.stop_price, "stop_loss"), (trader.liquidation_price(), "liquidation"))
                if trigger is not None and self._reached(trigger, book, candles)
            ]
            if reached:
                # Both reached: the higher price came first on the way down, as in Replay.
                trigger, purpose = max(reached)
                trader.closing = (purpose, trigger)
        if trader.closing is not None:
            purpose, at_price = trader.closing
            words = WORDS[purpose]
            sold = sell_size(book, cycle.position.size)
            if isinstance(sold, Refused):
                self._close_refused(now, words, sold)
                return True
            cause = f"the price reached {at_price}" if at_price is not None else "a person asked for it"
            reason = f"{words}: {cause}; {sold.size} HYPE sold through the order book at {sold.price}"
            trader.observe(now, sold.price)
            trader.close(now, purpose, self._sale(book, sold, f"{words}: sold through the bids"), reason)
            return True
        return False

    def _reached(self, trigger: Decimal, book: Book, candles: list[Candle]) -> bool:
        cycle = self.trader.cycle
        assert cycle is not None
        if book.bids and book.bids[0].price <= trigger:
            return True
        return any(candle_counts_for(cycle.started_at, c) and c.low <= trigger for c in candles)

    def _take_profit(self, now: datetime, book: Book, fresh_candles: Callable[[], list[Candle]]) -> None:
        trader = self.trader
        cycle = trader.cycle
        assert cycle is not None
        sold = sell_size(book, cycle.position.size)
        if isinstance(sold, Refused):
            if book.bids and book.bids[0].price >= cycle.take_profit_price:
                self._close_refused(now, "take-profit", sold)
            return
        if sold.notional < cycle.take_profit_price * sold.size:
            return
        # The price may have touched a grid order and come back between reads: fill those first.
        fresh = fresh_candles()
        filled = self._fill_passed(now, book, fresh)
        self._observe(now, book, fresh)
        if filled:
            sold_again = sell_size(book, cycle.position.size)
            if isinstance(sold_again, Refused):
                self._close_refused(now, "take-profit", sold_again)
                return
            sold = sold_again
            if sold.notional < cycle.take_profit_price * sold.size:
                trader.decide(
                    now,
                    Decision(
                        "take_profit_not_reached",
                        f"take-profit not reached after filling the passed grid orders: the book gives "
                        f"{sold.price}, take-profit is now {cycle.take_profit_price}",
                    ),
                    cycle.id,
                )
                return
        reason = (
            f"take-profit: selling {sold.size} HYPE in the order book gives {sold.price}, "
            f"at or above take-profit {cycle.take_profit_price}"
        )
        trader.close(now, "take_profit", self._sale(book, sold, "take-profit reached in the bids"), reason)

    def _close_refused(self, now: datetime, words: str, refused: Refused) -> None:
        trader = self.trader
        cycle = trader.cycle
        assert cycle is not None
        trader.refuse_once(
            now,
            Decision(
                "close_refused",
                f"{words} not done yet: {refused.reason}. The position stays open; "
                "the bot tries again with the next order book",
                {"problem": "book"},
            ),
        )

    @staticmethod
    def _sale(book: Book, sold: MarketFill, rule: str) -> Fill:
        return Fill(sold.price, sold.size, sold.notional, "book", _book_source(book, "bids", rule))


def _book_source(book: Book, side: str, rule: str) -> dict[str, Any]:
    """The whole side the order walked, so the fill can be calculated again from it."""
    levels: tuple[BookLevel, ...] = book.asks if side == "asks" else book.bids
    return {
        "type": "book",
        "rule": rule,
        "time": book.time.isoformat(),
        "side": side,
        "levels": [{"price": str(level.price), "size": str(level.size)} for level in levels],
    }


def _candle_json(candle: Candle) -> dict[str, str]:
    return {
        "open_time": candle.open_time.isoformat(),
        "open": str(candle.open),
        "high": str(candle.high),
        "low": str(candle.low),
        "close": str(candle.close),
    }

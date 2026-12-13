"""Paper fills from the order book and from candles: pure arithmetic, no database."""

from datetime import timedelta
from decimal import Decimal

from paperbot import paper
from paperbot.exchange import Book, BookLevel, Candle
from paperbot.paper import MarketFill, Refused
from tests.common import NOW


def d(value: str | int) -> Decimal:
    return Decimal(value)


def book(bids: list[tuple[str, str]], asks: list[tuple[str, str]]) -> Book:
    return Book(
        NOW,
        tuple(BookLevel(d(p), d(s)) for p, s in bids),
        tuple(BookLevel(d(p), d(s)) for p, s in asks),
    )


def candle(open_: str, high: str, low: str, close: str, minute: int = 0) -> Candle:
    start = NOW.replace(minute=0) + timedelta(minutes=minute)
    return Candle(
        start, start + timedelta(minutes=1) - timedelta(milliseconds=1), d(open_), d(high), d(low), d(close), d(1)
    )


BOOK = book(
    bids=[("99.9", "1"), ("99.8", "2"), ("99.5", "10")],
    asks=[("100", "1"), ("100.1", "2"), ("100.5", "10")],
)


def test_31_a_market_buy_walks_the_book_levels_and_its_average_price_includes_the_slippage() -> None:
    fill = paper.buy_with_budget(BOOK, d("400"), size_decimals=2)
    assert isinstance(fill, MarketFill)
    # 1 at 100, 2 at 100.1, then 99.8 USDC left buys 0.99 at 100.5 (rounded down to the size step).
    assert fill.taken == (BookLevel(d("100"), d("1")), BookLevel(d("100.1"), d("2")), BookLevel(d("100.5"), d("0.99")))
    assert fill.size == d("3.99")
    assert fill.notional == d("399.695")
    assert fill.notional <= 400
    # 399.695 / 3.99, truncated to 18 decimals: worse than the best ask, so the slippage is in the price.
    assert fill.price == d("100.174185463659147869")
    assert fill.price > BOOK.asks[0].price


def test_31_a_market_buy_inside_the_best_level_pays_that_price() -> None:
    fill = paper.buy_with_budget(BOOK, d("50"), size_decimals=2)
    assert isinstance(fill, MarketFill)
    assert (fill.size, fill.price) == (d("0.5"), d("100"))


def test_t09_32_a_market_buy_is_refused_when_the_book_lacks_volume() -> None:
    fill = paper.buy_with_budget(BOOK, d("5000"), size_decimals=2)
    assert isinstance(fill, Refused)
    assert "not enough volume in the order book" in fill.reason
    assert "13" in fill.reason


def test_t09_32_an_empty_ask_side_is_not_enough_volume() -> None:
    fill = paper.buy_with_budget(book(bids=[("99.9", "1")], asks=[]), d("50"), size_decimals=2)
    assert fill == Refused("the order book has no sellers")


def test_t09_32_a_budget_smaller_than_one_size_step_is_refused() -> None:
    fill = paper.buy_with_budget(BOOK, d("0.5"), size_decimals=2)
    assert isinstance(fill, Refused)
    assert "smallest size step" in fill.reason


def test_t09_32_a_market_sell_is_refused_when_the_bids_hold_less_than_the_position() -> None:
    fill = paper.sell_size(BOOK, d("13.01"))
    assert isinstance(fill, Refused)
    assert "selling 13.01 HYPE needs more than the 13 HYPE in the 3 bid levels shown" in fill.reason


def test_t09_32_an_empty_bid_side_is_not_enough_volume() -> None:
    fill = paper.sell_size(book(bids=[], asks=[("100", "1")]), d("1"))
    assert fill == Refused("the order book has no buyers")


def test_a_market_sell_walks_the_bids_down() -> None:
    fill = paper.sell_size(BOOK, d("4"))
    assert isinstance(fill, MarketFill)
    assert fill.taken == (BookLevel(d("99.9"), d("1")), BookLevel(d("99.8"), d("2")), BookLevel(d("99.5"), d("1")))
    assert fill.notional == d("399.0")
    assert fill.price == d("99.75")


def test_the_average_price_is_truncated_to_18_decimals() -> None:
    assert paper.average_price(d("100"), d("3")) == d("33.333333333333333333")
    assert paper.average_price(d("200"), d("3")) == d("66.666666666666666666")


def test_33_a_limit_order_fills_when_the_best_ask_drops_below_its_price() -> None:
    assert paper.book_went_through(d("100.1"), BOOK)
    assert not paper.book_went_through(d("100"), BOOK)
    assert not paper.book_went_through(d("99"), BOOK)
    assert not paper.book_went_through(d("100.1"), book(bids=[("99", "1")], asks=[]))


def test_34_a_limit_order_fills_when_a_1_minute_low_is_strictly_below_its_price_a_touch_is_not_enough() -> None:
    assert paper.candle_went_through(d("99.2"), candle("100", "100", "99.19", "99.5"))
    assert not paper.candle_went_through(d("99.2"), candle("100", "100", "99.2", "99.5"))


def test_36_the_candle_of_the_minute_an_order_was_placed_is_ignored_for_that_order() -> None:
    placed = NOW.replace(minute=10, second=42)
    assert not paper.candle_counts_for(placed, candle("100", "100", "90", "95", minute=10))
    assert not paper.candle_counts_for(placed, candle("100", "100", "90", "95", minute=9))
    assert paper.candle_counts_for(placed, candle("100", "100", "90", "95", minute=11))


def test_49_replay_entry_price_is_the_open_plus_slippage_rounded_up() -> None:
    assert paper.replay_buy_price(d("100"), d("0.0005")) == d("100.05")
    assert paper.replay_buy_price(d("27.12345"), d("0.0005")) == d("27.13701173")


def test_52_replay_take_profit_counts_when_the_high_minus_slippage_reaches_it() -> None:
    assert paper.replay_take_profit_reached(d("100.05"), d("0.0005"), d("99.999975"))
    assert not paper.replay_take_profit_reached(d("100.05"), d("0.0005"), d("99.999976"))


def test_t20_53_replay_stop_fills_at_the_stop_minus_slippage_or_at_the_open_if_the_candle_opened_below() -> None:
    assert paper.replay_forced_sell_price(d("60"), candle_open=d("62"), slippage=d("0.0005")) == d("59.97")
    assert paper.replay_forced_sell_price(d("60"), candle_open=d("58"), slippage=d("0.0005")) == d("57.971")
    assert paper.replay_forced_sell_price(d("60.123457"), d("70"), d("0.0005")) == d("60.09339527")

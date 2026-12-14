"""Live mode, one order book at a time: paper fills, take-profit, stop-loss, liquidation, funding, accounting."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from paperbot.exchange import AssetInfo, Book, BookLevel, Candle
from paperbot.freshness import Freshness
from paperbot.grid import level_price
from paperbot.live import LiveSession
from paperbot.params import StrategyParams
from paperbot.store import MemoryStore
from paperbot.strategy import Market
from paperbot.trader import Trader
from tests.common import HYPE, NOW

ASSET = AssetInfo("HYPE", listed=True, size_decimals=2, max_leverage=10, oracle_price=None, funding_rate=None)
PARAMS = StrategyParams()
DEEP = "1000"


def d(value: str | int) -> Decimal:
    return Decimal(value)


def at(seconds: int) -> datetime:
    return NOW + timedelta(seconds=seconds)


def book(when: datetime, asks: Sequence[tuple[str, str]] = (), bids: Sequence[tuple[str, str]] = ()) -> Book:
    return Book(
        when,
        tuple(BookLevel(d(p), d(s)) for p, s in bids),
        tuple(BookLevel(d(p), d(s)) for p, s in asks),
    )


def at_price(when: datetime, price: str, size: str = DEEP) -> Book:
    """A deep book around one price: asks at it, bids just below."""
    return book(when, asks=[(price, size)], bids=[(price, size)])


def minute(start: datetime, low: str, high: str = "100") -> Candle:
    start = start.replace(second=0, microsecond=0)
    return Candle(start, start + timedelta(seconds=59.999), d(high), d(high), d(low), d(high), d(1))


class Live:
    """A live session on an in-memory store, with helpers to feed it order books."""

    def __init__(self, capital: str = "10000", params: StrategyParams = PARAMS) -> None:
        self.store = MemoryStore()
        self.trader = Trader("live", self.store, d(capital), HYPE)
        self.session = LiveSession(self.trader)
        self.params = params

    def step(
        self,
        current: Book,
        candles: Sequence[Candle] = (),
        fresh: Sequence[Candle] = (),
        stale: bool = False,
        params: StrategyParams | None = None,
    ) -> None:
        price = current.asks[0].price if current.asks else d("100")
        freshness = Freshness(("the order book is 12 s old (limit 10 s)",) if stale else ())
        market = Market("HYPE", ASSET, HYPE, price, freshness)
        self.session.step(current.time, params or self.params, market, current, list(candles), lambda: list(fresh))

    def start(self, price: str = "100") -> None:
        self.step(at_price(at(0), price))
        assert self.trader.cycle is not None

    def rows(self, table: str, **match: Any) -> list[dict[str, Any]]:
        return self.store.rows(table, **match)

    def buys(self) -> list[tuple[object, object]]:
        return [(row["level"], row["price"]) for row in self.rows("fills", side="buy")]

    def actions(self) -> list[object]:
        return [row["action"] for row in self.rows("decisions")]


def test_06_the_grid_is_built_from_the_average_fill_price_of_the_first_market_order() -> None:
    live = Live()
    live.step(book(at(0), asks=[("100", "1"), ("100.5", DEEP)], bids=[("99.9", DEEP)]))
    cycle = live.trader.cycle
    assert cycle is not None
    # 184.47 USDC: 1 HYPE at 100, then 0.84 at 100.5.
    # 184.42 / 1.84, truncated to 18 decimals.
    assert cycle.entry_price == d("100.228260869565217391")
    assert cycle.position.size == d("1.84")
    for order in cycle.orders:
        assert order.price == level_price(cycle.entry_price, order.level, PARAMS, HYPE)
    assert cycle.orders[0].price == d("99.471")


def test_06_order_0_is_the_fill_its_size_is_not_recalculated_and_it_costs_at_most_its_share() -> None:
    live = Live()
    live.step(book(at(0), asks=[("100", "1"), ("100.5", DEEP)], bids=[("99.9", DEEP)]))
    entry = live.rows("orders", level=0)[0]
    fill = live.rows("fills", level=0)[0]
    assert entry["size"] == fill["size"] == d("1.84")
    share = d("10000") / sum(d("1.25") ** i for i in range(12))
    assert fill["notional"] == d("184.42") <= share


def test_31_order_0_pays_the_taker_fee_on_its_notional() -> None:
    live = Live()
    live.start()
    fill = live.rows("fills", level=0)[0]
    assert (fill["liquidity"], fill["fee_rate"], fill["fee"]) == ("taker", d("0.00045"), d("184") * d("0.00045"))


def test_t09_no_cycle_when_the_ask_side_is_empty_and_the_reason_is_written_once() -> None:
    live = Live()
    live.step(book(at(0), asks=[], bids=[("99.9", DEEP)]))
    live.step(book(at(2), asks=[], bids=[("99.9", DEEP)]))
    assert live.trader.cycle is None
    assert live.rows("cycles") == []
    refusals = live.rows("decisions", action="cycle_not_started")
    assert [row["reason"] for row in refusals] == ["cycle not started: the order book has no sellers"]


def test_t09_no_cycle_when_the_asks_hold_less_than_order_0() -> None:
    live = Live()
    live.step(book(at(0), asks=[("100", "1"), ("100.5", "0.5")], bids=[("99.9", DEEP)]))
    assert live.trader.cycle is None
    (refusal,) = live.rows("decisions", action="cycle_not_started")
    assert "not enough volume in the order book" in str(refusal["reason"])


def test_33_35_a_grid_order_fills_at_its_own_price_with_maker_fee_when_the_best_ask_drops_below_it() -> None:
    live = Live()
    live.start()
    live.step(at_price(at(2), "99.245"))
    assert live.buys() == [(0, d("100"))]
    live.step(at_price(at(4), "99.24"))
    assert live.buys() == [(0, d("100")), (1, d("99.245"))]
    fill = live.rows("fills", level=1)[0]
    assert (fill["size"], fill["notional"]) == (d("2.32"), d("99.245") * d("2.32"))
    assert (fill["liquidity"], fill["fee"]) == ("maker", d("99.245") * d("2.32") * d("0.00015"))


def test_34_36_a_1_minute_low_below_the_order_fills_it_but_not_the_candle_of_the_minute_it_was_placed() -> None:
    live = Live()
    live.start()
    placed_minute = minute(at(0), low="90")
    live.step(at_price(at(2), "100"), candles=[placed_minute])
    assert live.buys() == [(0, d("100"))]
    touch = minute(at(60), low="99.245")
    live.step(at_price(at(62), "100"), candles=[placed_minute, touch])
    assert live.buys() == [(0, d("100"))]
    through = minute(at(120), low="99.24")
    live.step(at_price(at(122), "100"), candles=[placed_minute, touch, through])
    assert live.buys() == [(0, d("100")), (1, d("99.245"))]
    source = live.rows("fills", level=1)[0]["source"]
    assert isinstance(source, dict)
    assert source["type"] == "candle_1m"
    assert source["candle"]["low"] == "99.24"


def test_t11_37_a_fall_through_several_levels_between_reads_fills_all_of_them() -> None:
    live = Live()
    live.start()
    live.step(at_price(at(2), "95.7"))
    assert live.buys() == [(0, d("100")), (1, d("99.245")), (2, d("97.711"))]
    cycle = live.trader.cycle
    assert cycle is not None
    cost = d("184") + d("99.245") * d("2.32") + d("97.711") * d("2.94")
    assert (cycle.position.size, cycle.position.cost) == (d("7.1"), cost)
    # Average 701.51874 / 7.1 = 98.8054563…, plus 0.6%, rounded up to 8 decimals.
    assert cycle.take_profit_price == d("99.39828908")
    saved = live.rows("cycles")[0]
    assert (saved["filled_levels"], saved["take_profit_price"]) == (3, d("99.39828908"))


def test_t12_once_the_whole_grid_has_filled_no_order_is_left_and_grid_exhausted_is_announced_once() -> None:
    live = Live()
    live.start()
    live.step(at_price(at(2), "64"))
    cycle = live.trader.cycle
    assert cycle is not None
    assert len(live.buys()) == PARAMS.order_count
    assert cycle.open_orders == []

    live.step(at_price(at(4), "60"))
    live.step(at_price(at(6), "50"))
    assert len(live.buys()) == PARAMS.order_count, "no orders below the last level"
    assert live.rows("cycles")[0]["status"] == "open"
    assert live.rows("cycles")[0]["grid_exhausted_at"] == at(2)
    events = live.rows("events", type="grid_exhausted")
    assert len(events) == 1
    assert events[0]["message"].startswith("All 12 orders of cycle 1 have filled; no orders below 65")


def test_t01_38_a_level_fills_only_once_while_the_price_hovers_around_it() -> None:
    live = Live()
    live.start()
    for second, price in enumerate(["99.2", "99.3", "99.2", "99.25", "99.1"], start=1):
        live.step(at_price(at(2 * second), price))
    assert live.buys() == [(0, d("100")), (1, d("99.245"))]
    assert len(live.rows("orders", level=1)) == 1


def test_39_take_profit_counts_the_price_the_whole_position_sells_at_in_the_book() -> None:
    live = Live()
    live.start()
    # Take-profit is 100.6. The best bid is above it, but only 1 of the 1.84 HYPE sells there.
    thin_top = book(at(2), asks=[("101", DEEP)], bids=[("100.7", "1"), ("100.4", DEEP)])
    live.step(thin_top)
    assert live.trader.cycle is not None
    live.step(book(at(4), asks=[("101", DEEP)], bids=[("100.7", "1"), ("100.6", DEEP)]))
    assert live.trader.cycle is None
    sale = live.rows("fills", side="sell")[0]
    assert sale["notional"] == d("100.7") + d("100.6") * d("0.84")


def test_40_before_take_profit_fresh_1_minute_candles_fill_the_passed_levels_first() -> None:
    live = Live()
    live.start()
    passed = minute(at(60), low="99")
    live.step(at_price(at(62), "100.7"), fresh=[passed])
    assert live.trader.cycle is None
    assert live.buys() == [(0, d("100")), (1, d("99.245"))]
    sale = live.rows("fills", side="sell")[0]
    assert sale["size"] == d("4.16")


def test_41_if_such_a_fill_moves_take_profit_above_the_book_price_the_cycle_stays_open() -> None:
    live = Live()
    live.start()
    passed = minute(at(60), low="99")
    # 1.84 HYPE would sell at 100.7, at or above 100.6. After level 1 fills, 4.16 HYPE sell at 99.81…,
    # below the new take-profit 100.17…
    bids = [("100.7", "2"), ("99", DEEP)]
    live.step(book(at(62), asks=[("101", DEEP)], bids=bids), fresh=[passed])
    cycle = live.trader.cycle
    assert cycle is not None
    assert cycle.position.size == d("4.16")
    assert live.rows("fills", side="sell") == []
    (decision,) = live.rows("decisions", action="take_profit_not_reached")
    assert "take-profit is now 100.17641597" in str(decision["reason"])


def test_44_the_liquidation_price_uses_5_percent_maintenance_margin_and_the_cross_margin_formula() -> None:
    live = Live()
    live.start()
    live.step(at_price(at(2), "95.7"))
    cycle = live.trader.cycle
    assert cycle is not None
    cash = live.trader.cash
    expected = (cycle.position.cost - cash) / (cycle.position.size * d("0.95"))
    assert expected < 0
    assert live.trader.liquidation_price() is None
    # With a fifth of the capital as deposit and 2x allowed, the full grid is liquidated near 40.
    big = Live(params=replace(PARAMS, deposit_fraction=d("0.2"), max_grid_to_capital=d("2")))
    big.start()
    big.step(at_price(at(2), "64.99"))
    cycle = big.trader.cycle
    assert cycle is not None
    assert cycle.filled_levels == 12
    exact = (cycle.position.cost - big.trader.cash) / (cycle.position.size * d("0.95"))
    liquidation = big.trader.liquidation_price()
    assert liquidation is not None
    assert liquidation == exact.quantize(d("0.00000001"), rounding="ROUND_CEILING")
    assert d("40") < liquidation < d("41")


def test_42_funding_a_long_pays_at_a_positive_rate_and_receives_at_a_negative_one() -> None:
    live = Live()
    live.start()
    hour = NOW.replace(minute=0) + timedelta(hours=1)
    assert live.trader.pay_funding(hour, d("0.0000125"), d("100"), "oracle")
    assert live.trader.pay_funding(hour + timedelta(hours=1), d("-0.0001"), d("100"), "oracle")
    amounts = [row["amount"] for row in live.rows("funding_payments")]
    assert amounts == [-d("1.84") * 100 * d("0.0000125"), d("1.84") * 100 * d("0.0001")]
    assert live.rows("ledger_entries", kind="funding")[1]["amount"] == d("0.0184")


def test_b_funding_is_paid_once_per_hour_and_only_while_a_position_is_open() -> None:
    live = Live()
    hour = NOW.replace(minute=0) + timedelta(hours=1)
    assert not live.trader.pay_funding(NOW.replace(minute=0), d("0.0000125"), d("100"), "oracle")
    live.start()
    # The funding time before the cycle started: no position held at that moment.
    assert not live.trader.pay_funding(NOW.replace(minute=0), d("0.0000125"), d("100"), "oracle")
    assert live.trader.pay_funding(hour, d("0.0000125"), d("100"), "oracle")
    assert not live.trader.pay_funding(hour, d("0.0000125"), d("100"), "oracle")
    live.step(at_price(at(2), "100.7"))
    assert live.trader.cycle is None
    assert not live.trader.pay_funding(hour + timedelta(hours=1), d("0.0000125"), d("100"), "oracle")
    assert len(live.rows("funding_payments")) == 1


def test_45_equity_is_start_plus_closed_plus_open_minus_fees_plus_funding_to_the_last_digit() -> None:
    live = Live()
    live.start()
    live.step(at_price(at(2), "100.7"))
    live.step(at_price(at(4), "100"))
    live.step(at_price(at(6), "97"))
    live.trader.pay_funding(NOW.replace(minute=0) + timedelta(hours=1), d("0.0000125"), d("97.5"), "oracle")
    cycles = live.rows("cycles")
    closed = sum((row["result"] for row in cycles if row["status"] == "closed"), d(0))
    cycle = live.trader.cycle
    assert cycle is not None
    open_result = cycle.position.size * d("96.5") - cycle.position.cost
    fees_open, funding_open = cycle.fees, cycle.funding
    assert live.trader.equity(d("96.5")) == d("10000") + closed + open_result - fees_open + funding_open
    ledger = sum((row["amount"] for row in live.rows("ledger_entries")), d(0))
    assert live.trader.cash == d("10000") + ledger
    assert live.rows("ledger_entries")[-1]["balance_after"] == live.trader.cash


def test_46_a_full_cycle_checked_by_hand_entry_three_averaging_fills_funding_take_profit() -> None:
    """The numbers below were worked out by hand with exact fractions, not with the engine."""
    live = Live()
    live.start()
    live.step(at_price(at(2), "95.6"))
    assert live.buys() == [(0, d("100")), (1, d("99.245")), (2, d("97.711")), (3, d("95.622"))]
    cycle = live.trader.cycle
    assert cycle is not None
    assert (cycle.position.size, cycle.position.cost) == (d("10.86"), d("1061.05746"))
    assert cycle.take_profit_price == d("98.28948479")
    live.trader.pay_funding(NOW.replace(minute=0) + timedelta(hours=1), d("0.0000125"), d("96"), "oracle")
    assert cycle.funding == d("-0.013032")
    live.step(at_price(at(3602), "98.28"))
    assert live.trader.cycle is not None
    live.step(at_price(at(3604), "98.5"))
    assert live.trader.cycle is None
    (row,) = live.rows("cycles")
    assert (row["status"], row["close_reason"]) == ("closed", "take_profit")
    # Fees: 0.0828 + 0.03453726 + 0.043090551 + 0.053930808 + 0.4813695 (sale of 10.86 at 98.5, taker).
    assert row["fees"] == d("0.695728119")
    assert row["result"] == d("7.943779881")
    assert live.trader.cash == d("10007.943779881")
    assert live.rows("ledger_entries")[-1]["balance_after"] == d("10007.943779881")


def test_47_every_fill_and_funding_payment_saves_the_data_needed_to_check_it_again() -> None:
    live = Live()
    live.step(book(at(0), asks=[("100", "1"), ("100.5", DEEP)], bids=[("99.9", DEEP)]))
    live.step(at_price(at(2), "100"), candles=[minute(at(60), low="99")])
    live.trader.pay_funding(NOW.replace(minute=0) + timedelta(hours=1), d("0.0000125"), d("99.5"), "oracle")
    live.step(at_price(at(4), "101"))
    fills = live.rows("fills")
    assert [row["trigger"] for row in fills] == ["book", "candle_1m", "book"]
    entry, grid, sale = (row["source"] for row in fills)
    assert isinstance(entry, dict) and isinstance(grid, dict) and isinstance(sale, dict)
    assert entry["side"] == "asks"
    assert entry["levels"] == [{"price": "100", "size": "1"}, {"price": "100.5", "size": DEEP}]
    assert grid["order_placed_at"] == at(0).isoformat()
    assert grid["candle"]["low"] == "99"
    assert sale["side"] == "bids"
    assert sale["levels"] == [{"price": "101", "size": DEEP}]
    rules = live.rows("cycles")[0]["rules"]
    assert rules == {
        "size_decimals": 2,
        "price_significant_figures": 5,
        "price_max_decimals": 4,
        "min_order_value": "10",
        "maintenance_margin_rate": "0.05",
    }
    (payment,) = live.rows("funding_payments")
    assert (payment["rate"], payment["price"], payment["price_source"]) == (d("0.0000125"), d("99.5"), "oracle")
    # 1.84 from order 0, 2.31 from grid order 2 at 99.471.
    assert payment["position_size"] == d("4.15")


def test_18_new_settings_apply_from_the_next_cycle_the_current_cycle_keeps_its_grid() -> None:
    live = Live()
    live.start()
    wider = replace(PARAMS, take_profit=d("0.01"), order_count=6)
    live.step(at_price(at(2), "100.5"), params=wider)
    cycle = live.trader.cycle
    assert cycle is not None
    assert cycle.take_profit_price == d("100.6")
    assert len(cycle.orders) == 11
    live.step(at_price(at(4), "100.6"), params=wider)
    live.step(at_price(at(6), "100"), params=wider)
    cycle = live.trader.cycle
    assert cycle is not None and cycle.number == 2
    assert (cycle.take_profit_price, len(cycle.orders)) == (d("101"), 5)
    saved = [row["params"] for row in live.rows("cycles")]
    assert [p["take_profit"] for p in saved] == ["0.006", "0.01"]


def test_t08_nothing_is_filled_or_closed_on_stale_data() -> None:
    live = Live()
    live.step(at_price(at(0), "100"), stale=True)
    assert live.trader.cycle is None
    live.start()
    live.step(at_price(at(2), "90"), stale=True)
    live.step(at_price(at(4), "120"), stale=True)
    assert live.buys() == [(0, d("100"))]
    assert live.trader.cycle is not None
    nothing = live.rows("decisions", action="nothing_done")
    assert [row["reason"] for row in nothing] == [
        "nothing done: market data is stale: the order book is 12 s old (limit 10 s)",
        "nothing done: market data is stale: the order book is 12 s old (limit 10 s)",
    ]
    assert nothing[0]["decided_at"] == at(0) and nothing[1]["decided_at"] == at(2)


def test_f_take_profit_with_a_short_book_keeps_the_position_open_says_why_once_and_tries_again() -> None:
    live = Live()
    live.start()
    short = book(at(2), asks=[("101", DEEP)], bids=[("100.7", "1")])
    live.step(short)
    live.step(replace(short, time=at(4)))
    assert live.trader.cycle is not None
    (refusal,) = live.rows("decisions", action="close_refused")
    assert str(refusal["reason"]).startswith("take-profit not done yet: not enough volume in the order book")
    live.step(at_price(at(6), "100.7"))
    assert live.trader.cycle is None


def test_f_a_stop_with_a_short_book_keeps_trying_even_after_the_price_comes_back() -> None:
    live = Live(params=replace(PARAMS, stop_loss=d("0.4")))
    live.start()
    live.step(at_price(at(2), "64.99"))
    assert live.trader.cycle is not None
    short = book(at(4), asks=[("60", DEEP)], bids=[("59.9", "1")])
    live.step(short)
    live.step(replace(short, time=at(5)))
    live.step(book(at(6), asks=[("60", DEEP)], bids=[]))
    assert live.trader.cycle is not None
    refusals = [row["reason"] for row in live.rows("decisions", action="close_refused")]
    assert len(refusals) == 2
    assert refusals[0].startswith("stop-loss not done yet: not enough volume in the order book")
    assert refusals[1] == (
        "stop-loss not done yet: the order book has no buyers. The position stays open; "
        "the bot tries again with the next order book"
    )
    live.step(at_price(at(8), "62"))
    assert live.trader.cycle is None
    (row,) = live.rows("cycles")
    assert row["close_reason"] == "stop_loss"
    assert live.rows("fills", side="sell")[0]["price"] == d("62")


def test_c_levels_the_price_passed_fill_before_a_stop_closes_the_position() -> None:
    live = Live(params=replace(PARAMS, stop_loss=d("0.4")))
    live.start()
    live.step(at_price(at(2), "59"))
    fills = live.rows("fills")
    assert [row["level"] for row in fills] == [*range(12), None]
    assert fills[-1]["side"] == "sell"
    (row,) = live.rows("cycles")
    assert (row["close_reason"], row["filled_levels"]) == ("stop_loss", 12)


def test_a_liquidation_closes_the_position_records_the_loss_and_waits_for_a_person() -> None:
    live = Live(params=replace(PARAMS, deposit_fraction=d("0.2"), max_grid_to_capital=d("2")))
    live.start()
    live.step(at_price(at(2), "64.99"))
    liquidation = live.trader.liquidation_price()
    assert liquidation is not None
    live.step(at_price(at(4), str(liquidation)))
    assert live.trader.cycle is None
    (row,) = live.rows("cycles")
    assert row["close_reason"] == "liquidation"
    result = row["result"]
    assert isinstance(result, Decimal) and result < d("-9000")
    assert live.trader.cash == d("10000") + result
    events = [r["type"] for r in live.rows("events")]
    assert events[-1] == "cycle_closed"
    live.step(at_price(at(6), "100"))
    live.step(at_price(at(8), "100"))
    assert live.trader.cycle is None
    waiting = live.rows("decisions", action="cycle_not_started")
    assert [r["reason"] for r in waiting] == [
        "cycle not started: waiting for a person to allow a new cycle (cycle 1 was closed by liquidation)"
    ]


def test_the_1_minute_low_before_a_take_profit_counts_for_the_largest_open_loss() -> None:
    live = Live()
    live.start()
    dip = minute(at(60), low="99.3")
    live.step(at_price(at(62), "100.7"), candles=[dip], fresh=[dip])
    assert live.trader.cycle is None
    (cycle,) = live.rows("cycles")
    assert cycle["max_drawdown"] == d("184") - d("1.84") * d("99.3")
    assert live.trader.max_drawdown == (d("0.0828") + d("184") - d("1.84") * d("99.3")) / d("10000")


def test_a_fresh_candle_read_before_take_profit_counts_too() -> None:
    live = Live()
    live.start()
    live.step(at_price(at(62), "100.7"), fresh=[minute(at(60), low="99.25")])
    (cycle,) = live.rows("cycles")
    assert cycle["max_drawdown"] == d("184") - d("1.84") * d("99.25")

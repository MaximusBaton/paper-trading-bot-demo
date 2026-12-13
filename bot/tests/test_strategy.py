"""Checks before a new cycle: each refusal has a reason in words, with numbers."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from paperbot.exchange import AssetInfo
from paperbot.freshness import Freshness, check_freshness
from paperbot.journal import Decision
from paperbot.params import StrategyParams
from paperbot.strategy import NOT_STARTED, STARTED, Market, check_new_cycle
from tests.common import HYPE, NOW

ASSET = AssetInfo("HYPE", listed=True, size_decimals=2, max_leverage=10, oracle_price=None, funding_rate=None)
FRESH = Freshness(())
MARKET = Market("HYPE", ASSET, HYPE, Decimal(100), FRESH)
CAPITAL = Decimal("10000")


def refused(decision: Decision, problem: str) -> None:
    assert decision.action == NOT_STARTED
    assert decision.details["problem"] == problem
    assert decision.reason.startswith("cycle not started: ")


def test_a_cycle_starts_with_the_default_settings_and_10000_usdc() -> None:
    decision = check_new_cycle(MARKET, StrategyParams(), CAPITAL)
    assert decision.action == STARTED
    assert decision.reason == (
        "cycle started: grid of 9,993.78 USDC in 12 orders from 100 down to 65.000, first order 184.00 USDC at market"
    )


def test_t10_no_cycle_when_first_order_after_rounding_is_below_10_usdc_reason_names_minimum_capital() -> None:
    # 500 USDC: first order 500 / 54.2077 = 9.22 USDC, below the exchange minimum of 10 USDC.
    decision = check_new_cycle(MARKET, StrategyParams(), Decimal("500"))
    refused(decision, "first_order_below_minimum")
    # 10 USDC at a price of 100 is 0.10 HYPE; 0.10 * 100 / (184.48 / 10,000) = 542.08 USDC.
    assert decision.details["minimum_capital"] == "542.08"
    assert decision.reason == (
        "cycle not started: first order below minimum: 9.00 USDC after rounding, the exchange minimum "
        "is 10.00 USDC. Capital of at least 542.08 USDC is needed at the current price of 100"
    )
    # With exactly that capital the cycle starts.
    assert check_new_cycle(MARKET, StrategyParams(), Decimal("542.08")).action == STARTED


def test_t13_no_cycle_when_grid_is_larger_than_1x_capital_reason_with_numbers() -> None:
    decision = check_new_cycle(MARKET, StrategyParams(deposit_fraction=Decimal("0.2")), CAPITAL)
    refused(decision, "grid_above_limit")
    assert decision.reason == (
        "cycle not started: the grid of 20,000.00 USDC is 2.00x the capital of 10,000.00 USDC, "
        "the limit is 1.00x. The limit changes only in the settings"
    )


def test_t13_no_cycle_when_liquidation_price_is_inside_the_grid_range() -> None:
    # A 6x grid, with the limit raised to 6x on purpose. Before rounding the liquidation price is
    # (cost - capital) / (size * 0.95) = 5 * 76.552 / (6 * 0.95) = 67.15; with rounded orders 67.148.
    # Both are above the last order at 65.
    params = StrategyParams(deposit_fraction=Decimal("0.6"), max_grid_to_capital=Decimal("6"))
    decision = check_new_cycle(MARKET, params, CAPITAL)
    refused(decision, "liquidation_inside_grid")
    assert decision.reason == (
        "cycle not started: with the whole grid filled the account would be liquidated at 67.148, "
        "inside the grid, which goes down to 65.000"
    )


def test_t13_the_1x_limit_changes_only_by_an_explicit_setting() -> None:
    fifth = StrategyParams(deposit_fraction=Decimal("0.2"))
    refused(check_new_cycle(MARKET, fifth, CAPITAL), "grid_above_limit")
    # Raised in the settings to 2x: the 2x grid is allowed (liquidation at 40.3 is below the grid).
    raised = replace(fifth, max_grid_to_capital=Decimal("2"))
    assert check_new_cycle(MARKET, raised, CAPITAL).action == STARTED


def test_t21_no_cycle_when_exchange_lowers_hype_leverage_below_10x() -> None:
    market = replace(MARKET, asset=replace(ASSET, max_leverage=5))
    decision = check_new_cycle(market, StrategyParams(), CAPITAL)
    refused(decision, "leverage_limit")
    assert decision.reason == (
        "cycle not started: the exchange now allows at most 5x leverage for HYPE, the strategy needs 10x"
    )


@pytest.mark.parametrize("asset", [replace(ASSET, listed=False), None])
def test_t21_no_cycle_when_hype_is_no_longer_listed(asset: AssetInfo | None) -> None:
    decision = check_new_cycle(replace(MARKET, asset=asset), StrategyParams(), CAPITAL)
    refused(decision, "not_listed")
    assert decision.reason == "cycle not started: HYPE is no longer listed on the exchange"


@pytest.mark.parametrize("stop_loss", ["0.3", "0.35"])
def test_stop_loss_not_further_below_first_order_than_grid_overlap_is_rejected(stop_loss: str) -> None:
    params = StrategyParams(stop_loss=Decimal(stop_loss))
    assert params.problems()
    decision = check_new_cycle(MARKET, params, CAPITAL)
    refused(decision, "settings")
    assert "further down than the grid overlap of 35.0%" in decision.reason


def test_stop_loss_further_below_first_order_than_grid_overlap_is_accepted() -> None:
    assert StrategyParams(stop_loss=Decimal("0.4")).problems() == []
    assert StrategyParams(stop_loss=None).problems() == []


@pytest.mark.parametrize(
    ("book_age", "candles_age", "newest_candle_age", "text"),
    [
        (11, 5, 30, "the order book is 11 s old (limit 10 s)"),
        (1, 31, 30, "1-minute candles were last received 31 s ago (limit 30 s)"),
        (1, 5, 121, "the newest 1-minute candle started 121 s ago"),
    ],
)
def test_t08_stale_data_blocks_a_new_cycle_and_says_which_data_is_old(
    book_age: int, candles_age: int, newest_candle_age: int, text: str
) -> None:
    freshness = check_freshness(
        NOW,
        NOW - timedelta(seconds=book_age),
        NOW - timedelta(seconds=candles_age),
        NOW - timedelta(seconds=newest_candle_age),
    )
    decision = check_new_cycle(replace(MARKET, freshness=freshness), StrategyParams(), CAPITAL)
    refused(decision, "stale_data")
    assert decision.reason == f"cycle not started: market data is stale: {text}"


def test_t08_data_within_the_limits_is_fresh() -> None:
    freshness = check_freshness(
        NOW, NOW - timedelta(seconds=10), NOW - timedelta(seconds=30), NOW - timedelta(seconds=120)
    )
    assert freshness.ok


def test_every_decision_including_refusals_has_a_reason_in_words() -> None:
    stale = check_freshness(NOW, None, None, None)
    cases = [
        check_new_cycle(MARKET, StrategyParams(), CAPITAL),
        check_new_cycle(replace(MARKET, freshness=stale), StrategyParams(), CAPITAL),
        check_new_cycle(replace(MARKET, asset=None), StrategyParams(), CAPITAL),
        check_new_cycle(replace(MARKET, asset=replace(ASSET, max_leverage=3)), StrategyParams(), CAPITAL),
        check_new_cycle(MARKET, StrategyParams(stop_loss=Decimal("0.1")), CAPITAL),
        check_new_cycle(MARKET, StrategyParams(deposit_fraction=Decimal("0.5")), CAPITAL),
        check_new_cycle(MARKET, StrategyParams(), Decimal("100")),
    ]
    assert len({decision.reason for decision in cases}) == len(cases)
    for decision in cases:
        assert decision.action in (STARTED, NOT_STARTED)
        assert decision.reason.startswith(("cycle started: ", "cycle not started: "))
        words = decision.reason.split(": ", 1)[1]
        assert len(words.split()) >= 6, decision.reason
        assert "None" not in decision.reason

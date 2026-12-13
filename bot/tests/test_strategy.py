"""Checks before a new cycle: each refusal has a reason in words, with numbers."""

import time
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest

from paperbot.exchange import AssetInfo
from paperbot.freshness import Freshness, check_freshness
from paperbot.grid import build_grid
from paperbot.journal import Decision
from paperbot.params import LIMITS, StrategyParams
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
    assert "further down than the grid overlap of 35%" in decision.reason


def test_stop_loss_further_below_first_order_than_grid_overlap_is_accepted() -> None:
    assert StrategyParams(stop_loss=Decimal("0.4")).problems() == []
    assert StrategyParams(stop_loss=None).problems() == []


@pytest.mark.parametrize(
    ("name", "value", "text"),
    [
        ("take_profit", "0", "take profit 0% must be from 0.1% to 10%"),
        ("take_profit", "-0.01", "take profit -1% must be from 0.1% to 10%"),
        ("density", "0", "density 0 must be from 0.5 to 3"),
        ("density", "-1", "density -1 must be from 0.5 to 3"),
        ("density", "1.63745", "density 1.63745 may have at most 2 decimals"),
        ("martingale", "-1", "martingale -100% must be from 0% to 100%"),
        ("stop_loss", "1.5", "stop-loss 150% must be from 1% to 95%"),
        ("deposit_fraction", "0", "deposit fraction 0% must be from 0.1% to 100%"),
        ("leverage", 0, "leverage 0x must be from 1x to 40x"),
        ("leverage", 41, "leverage 41x must be from 1x to 40x"),
        ("order_count", 1, "order count 1 must be from 2 to 50"),
        ("grid_overlap", "1", "grid overlap 100% must be from 1% to 90%"),
        ("max_grid_to_capital", "0", "max grid to capital 0x must be from 0.1x to 10x"),
        ("taker_fee", "-0.0001", "taker fee -0.01% must be from 0% to 1%"),
        ("maker_fee", "0.02", "maker fee 2% must be from 0% to 1%"),
        ("replay_slippage", "-0.0005", "replay slippage -0.05% must be from 0% to 1%"),
        ("taker_fee", "0.0004501", "taker fee 0.04501% may have at most 6 decimals"),
        ("maker_fee", "0.0000001", "maker fee 0.00001% may have at most 6 decimals"),
        ("replay_slippage", "0.00050001", "replay slippage 0.050001% may have at most 6 decimals"),
        (
            "drawdown_alert_2",
            "0.05",
            "drawdown limits must grow: first alert 10%, second alert 5%, no new cycles from 30%",
        ),
        (
            "drawdown_block",
            "0.2",
            "drawdown limits must grow: first alert 10%, second alert 20%, no new cycles from 20%",
        ),
    ],
)
def test_settings_outside_their_limits_are_refused_with_a_reason_instead_of_trading(
    name: str, value: str | int, text: str
) -> None:
    changes: dict[str, Any] = {name: Decimal(value) if isinstance(value, str) else value}
    params = replace(StrategyParams(), **changes)
    assert text in params.problems()
    decision = check_new_cycle(MARKET, params, CAPITAL)
    refused(decision, "settings")
    assert text in decision.reason


def test_settings_at_the_edges_of_their_limits_are_accepted() -> None:
    for name, (lowest, highest) in LIMITS.items():
        for value in (lowest, highest):
            changes: dict[str, Any] = {name: int(value) if name in ("leverage", "order_count") else value}
            params = replace(StrategyParams(), **changes)
            if name == "stop_loss" and value <= params.grid_overlap:
                continue
            if name.startswith("drawdown"):
                continue
            assert params.problems() == [], (name, value)


def test_the_slowest_allowed_grid_is_still_quick() -> None:
    # 50 orders and density 2.99 = 299/100: the exact price check raises to the powers 100 and 299.
    params = StrategyParams(order_count=50, density=Decimal("2.99"), max_grid_to_capital=Decimal("10"))
    started = time.perf_counter()
    build_grid(Decimal("61.578"), CAPITAL, params, HYPE)
    assert time.perf_counter() - started < 1


@pytest.mark.parametrize(("capital", "shown"), [("0", "0.00"), ("-120.5", "-120.50")])
def test_no_cycle_without_capital_left_with_a_clear_reason(capital: str, shown: str) -> None:
    decision = check_new_cycle(MARKET, StrategyParams(), Decimal(capital))
    refused(decision, "no_capital")
    assert decision.reason == (
        f"cycle not started: the account has no capital left ({shown} USDC). A person has to decide what to do next"
    )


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


def test_grid_size_is_rounded_down_to_8_decimals() -> None:
    params = StrategyParams(deposit_fraction=Decimal("0.333"), leverage=1)
    assert params.grid_size(Decimal("1234.56789012345")) == Decimal("411.11110741")

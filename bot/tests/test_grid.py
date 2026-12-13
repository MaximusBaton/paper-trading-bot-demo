"""The grid of STRATEGY.md: prices, sizes, rounding, and the loss of the whole grid at a price drop."""

from decimal import Decimal
from fractions import Fraction

import pytest

from paperbot.decimals import rounded
from paperbot.grid import (
    build_grid,
    formula_price,
    full_grid,
    full_grid_loss,
    is_at_or_below_formula,
    is_exhausted,
    remaining_levels,
    target_usdc,
)
from paperbot.params import StrategyParams
from paperbot.position import Position
from paperbot.risk import liquidation_price
from tests.common import HYPE

PARAMS = StrategyParams()
CAPITAL = Decimal("10000")
# Entry prices of different size, to check rounding at several magnitudes.
ENTRY_PRICES = [Decimal(p) for p in ("100", "100.05", "61.578", "60.475", "9.87654", "1234.5", "0.5")]


def test_grid_for_entry_price_100_has_prices_100_to_65_and_average_price_76_6() -> None:
    # STRATEGY.md: 100; 99.2; 97.7; 95.6; 93.1; 90.1; 86.7; 83.0; 79.0; 74.6; 70.0; 65.0, average 76.6.
    expected = ["100.0", "99.2", "97.7", "95.6", "93.1", "90.1", "86.7", "83.0", "79.0", "74.6", "70.0", "65.0"]
    prices = [str(rounded(formula_price(Decimal(100), i, PARAMS), 1)) for i in range(12)]
    assert prices == expected
    assert rounded(full_grid(Decimal(100), CAPITAL, PARAMS).average_price, 1) == Decimal("76.6")


def test_grid_for_entry_price_60_475_matches_the_reference_grid_within_0_002() -> None:
    # A reference grid at P = 60.475 from another grid calculator (Dec 12, 2026), rounded the same way.
    reference = ["60.475", "60.018", "59.091", "57.827", "56.28", "54.48",
               "52.449", "50.204", "47.758", "45.121", "42.302", "39.308"]  # fmt: skip
    grid = build_grid(Decimal("60.475"), Decimal("166"), PARAMS, HYPE)
    for level, expected in zip(grid, reference, strict=True):
        assert abs(level.price - Decimal(expected)) <= Decimal("0.002"), level


def test_each_order_is_1_25_times_the_previous_one_and_all_twelve_add_up_to_the_grid_size() -> None:
    usdc = target_usdc(CAPITAL, PARAMS)
    assert len(usdc) == 12
    for smaller, bigger in zip(usdc, usdc[1:], strict=False):
        assert bigger / smaller == Fraction(5, 4)
    assert sum(usdc) == CAPITAL
    # The first order: 10,000 / (1.25^0 + ... + 1.25^11) = 184.48 USDC.
    assert rounded(usdc[0], 2) == Decimal("184.48")


@pytest.mark.parametrize("entry", ENTRY_PRICES)
def test_order_sizes_are_rounded_down_so_the_grid_never_exceeds_1x_of_capital(entry: Decimal) -> None:
    grid = build_grid(entry, CAPITAL, PARAMS, HYPE)
    for level in grid:
        assert level.size == level.size.quantize(Decimal("0.01"))
        assert level.cost <= level.target_usdc
        # Rounded down by less than one size step.
        assert level.target_usdc - Fraction(level.cost) < Fraction(level.price) / 100
    assert sum(level.cost for level in grid) <= CAPITAL


@pytest.mark.parametrize("entry", ENTRY_PRICES)
def test_order_prices_follow_exchange_rules_5_significant_figures_at_most_4_decimals_rounded_down(
    entry: Decimal,
) -> None:
    for level in build_grid(entry, CAPITAL, PARAMS, HYPE)[1:]:
        price = level.price
        digits = price.normalize().as_tuple().digits
        decimals = -min(price.normalize().as_tuple().exponent, 0)  # type: ignore[operator]
        assert decimals <= 4, price
        assert len(digits) <= 5 or decimals == 0, price
        # Rounded down: at or below the formula, and the next valid price is above it.
        assert is_at_or_below_formula(price, entry, level.level, PARAMS)
        assert not is_at_or_below_formula(HYPE.price_above(price), entry, level.level, PARAMS)


def test_the_whole_engine_calculates_with_50_significant_digits() -> None:
    import decimal

    assert decimal.getcontext().prec == 50
    assert Decimal(1) / Decimal(3) == Decimal("0." + "3" * 50)


def test_the_exact_price_check_agrees_with_the_formula() -> None:
    # Order 1 at P = 100: 100 * (1 - 0.35 * (1/11)^1.6) = 99.2451863...
    assert is_at_or_below_formula(Decimal("99.2451"), Decimal(100), 1, PARAMS)
    assert is_at_or_below_formula(Decimal("99.2451863"), Decimal(100), 1, PARAMS)
    assert not is_at_or_below_formula(Decimal("99.2451864"), Decimal(100), 1, PARAMS)
    assert not is_at_or_below_formula(Decimal("99.2452"), Decimal(100), 1, PARAMS)
    assert is_at_or_below_formula(Decimal("65"), Decimal(100), 11, PARAMS)
    assert not is_at_or_below_formula(Decimal("65.0001"), Decimal(100), 11, PARAMS)


def test_grid_equals_capital_at_cycle_start_one_tenth_deposit_times_10x_leverage() -> None:
    assert PARAMS.deposit_fraction == Decimal("0.1")
    assert PARAMS.leverage == 10
    assert PARAMS.grid_size(Decimal("10000")) == Decimal("10000")
    assert PARAMS.grid_size(Decimal("12345.67")) == Decimal("12345.67")


@pytest.mark.parametrize(
    ("drop", "loss"),
    [("0.35", "15"), ("0.5", "35"), ("0.6", "48"), ("0.7", "61")],
)
def test_full_grid_loses_about_15_35_48_61_percent_after_a_35_50_60_70_percent_drop(drop: str, loss: str) -> None:
    # Loss of the whole grid, before fees and funding: 15.1%, 34.7%, 47.7%, 60.8% of capital.
    assert rounded(full_grid_loss(PARAMS, Decimal(drop)) * 100, 0) == Decimal(loss)


def test_with_a_tenth_deposit_no_liquidation_even_with_full_grid_and_with_a_fifth_at_about_60_percent_drop() -> None:
    tenth = full_grid(Decimal(100), PARAMS.grid_size(CAPITAL), PARAMS)
    assert liquidation_price(CAPITAL, tenth.size, tenth.cost, HYPE.maintenance_margin_rate) is None

    fifth_params = StrategyParams(deposit_fraction=Decimal("0.2"))
    fifth = full_grid(Decimal(100), fifth_params.grid_size(CAPITAL), fifth_params)
    price = liquidation_price(CAPITAL, fifth.size, fifth.cost, HYPE.maintenance_margin_rate)
    assert price is not None
    # About a 60% drop from 100: liquidation at 40.29.
    assert rounded(price, 2) == Decimal("40.29")


def test_take_profit_is_0_6_percent_above_average_price_and_moves_after_every_averaging_fill() -> None:
    grid = build_grid(Decimal(100), CAPITAL, PARAMS, HYPE)
    position = Position()
    previous_take_profit = None
    for level in grid:
        position = position.add(level.price, level.size)
        take_profit = position.take_profit_price(PARAMS.take_profit)
        target = position.average_price * Fraction("1.006")
        # Never below the target, and above it by less than the last rounding step.
        assert target <= take_profit < target + Fraction("0.00000001")
        if previous_take_profit is not None:
            assert take_profit < previous_take_profit
        previous_take_profit = take_profit
    # Entry only: 100 * 1.006 = 100.6.
    first = Position().add(Decimal(100), grid[0].size)
    assert first.take_profit_price(PARAMS.take_profit) == Decimal("100.6")


def test_t12_no_orders_below_the_last_level_once_the_whole_grid_has_filled() -> None:
    grid = build_grid(Decimal(100), CAPITAL, PARAMS, HYPE)
    filled: set[int] = set()
    for level in grid:
        assert not is_exhausted(grid, filled)
        filled.add(level.level)
    assert remaining_levels(grid, filled) == []
    assert is_exhausted(grid, filled)
    assert grid[-1].price == Decimal("65")

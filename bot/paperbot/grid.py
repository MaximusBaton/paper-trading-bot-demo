"""The order grid (STRATEGY.md). Order number i runs from 0 to n - 1, P is the entry price:

    price of order i = P * (1 - overlap * (i / (n - 1)) ** density)
    USDC of order i  = grid size * m**i / (m**0 + ... + m**(n - 1)),  m = 1 + martingale

Order 0 is the market order; its average fill price is P. The other orders are limit buys.
Prices are rounded down to a valid exchange price, sizes down to the exchange size step,
so the grid never costs more than the grid size.
"""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction

from paperbot.decimals import PRECISION, floor_to
from paperbot.exchange import TradingRules
from paperbot.params import StrategyParams


@dataclass(frozen=True)
class GridLevel:
    level: int
    price: Decimal
    size: Decimal
    target_usdc: Fraction

    @property
    def cost(self) -> Decimal:
        return self.price * self.size


def weights(params: StrategyParams) -> list[Fraction]:
    """Each order's share of the grid: every next one is (1 + martingale) times bigger."""
    m = 1 + Fraction(params.martingale)
    raw = [m**i for i in range(params.order_count)]
    total = sum(raw)
    return [w / total for w in raw]


def target_usdc(grid_size: Decimal, params: StrategyParams) -> list[Fraction]:
    """USDC planned for each order, before rounding."""
    return [Fraction(grid_size) * w for w in weights(params)]


def formula_price(entry_price: Decimal, level: int, params: StrategyParams) -> Decimal:
    """The price from the formula, before rounding to exchange rules."""
    with localcontext(prec=PRECISION):
        step = Decimal(level) / Decimal(params.order_count - 1)
        return entry_price * (1 - params.grid_overlap * step**params.density)


def is_at_or_below_formula(price: Decimal, entry_price: Decimal, level: int, params: StrategyParams) -> bool:
    """Exact check that price <= the formula price, without rounding anywhere.

    With density = a / b:  P - price >= overlap * P * (i / (n-1)) ** (a / b)
    is the same as        ((P - price) / (overlap * P)) ** b >= (i / (n-1)) ** a.
    """
    if level == 0:
        return price <= entry_price
    density = Fraction(params.density)
    left = (Fraction(entry_price) - Fraction(price)) / (Fraction(params.grid_overlap) * Fraction(entry_price))
    if left < 0:
        return False
    return left**density.denominator >= Fraction(level, params.order_count - 1) ** density.numerator


def level_price(entry_price: Decimal, level: int, params: StrategyParams, rules: TradingRules) -> Decimal:
    """The highest valid exchange price at or below the formula price."""
    price = rules.price_floor(formula_price(entry_price, level, params))
    # The formula is computed with 50 digits; the exact check settles the last step either way.
    while not is_at_or_below_formula(price, entry_price, level, params):
        price = rules.price_below(price)
    while is_at_or_below_formula(rules.price_above(price), entry_price, level, params):
        price = rules.price_above(price)
    return price


def build_grid(
    entry_price: Decimal, grid_size: Decimal, params: StrategyParams, rules: TradingRules
) -> list[GridLevel]:
    """All orders of a cycle. Level 0 is at the entry price: it is the market order already filled."""
    levels = []
    for level, usdc in enumerate(target_usdc(grid_size, params)):
        price = entry_price if level == 0 else level_price(entry_price, level, params, rules)
        size = floor_to(usdc / Fraction(price), rules.size_decimals)
        levels.append(GridLevel(level, price, size, usdc))
    return levels


def remaining_levels(grid: list[GridLevel], filled: set[int]) -> list[GridLevel]:
    """Limit orders still waiting. Empty once every level has filled: nothing is added below."""
    return [level for level in grid if level.level not in filled]


def is_exhausted(grid: list[GridLevel], filled: set[int]) -> bool:
    return not remaining_levels(grid, filled)


@dataclass(frozen=True)
class FullGrid:
    """The whole grid filled, without rounding, fees or funding: for the loss at a given price drop."""

    cost: Fraction
    size: Fraction

    @property
    def average_price(self) -> Fraction:
        return self.cost / self.size


def full_grid(entry_price: Decimal, grid_size: Decimal, params: StrategyParams) -> FullGrid:
    with localcontext(prec=PRECISION):
        prices = [Fraction(formula_price(entry_price, i, params)) for i in range(params.order_count)]
    usdc = target_usdc(grid_size, params)
    return FullGrid(
        cost=sum(usdc, Fraction(0)), size=sum((u / p for u, p in zip(usdc, prices, strict=True)), Fraction(0))
    )


def full_grid_loss(params: StrategyParams, drop: Decimal) -> Fraction:
    """Loss as a share of capital when the whole grid filled and the price is `drop` below entry."""
    capital = Decimal(1)
    grid = full_grid(Decimal(1), params.grid_size(capital), params)
    value = grid.size * (1 - Fraction(drop))
    return (grid.cost - value) / Fraction(capital)

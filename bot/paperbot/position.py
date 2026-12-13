"""The open position of a cycle: how much is bought, what it cost, where take-profit is."""

from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from paperbot.decimals import ceil_to

# Take-profit price is rounded up to this many decimals: never below the 0.6% target.
TAKE_PROFIT_DECIMALS = 8


@dataclass(frozen=True)
class Position:
    size: Decimal = Decimal(0)
    cost: Decimal = Decimal(0)

    def add(self, price: Decimal, size: Decimal) -> Position:
        return Position(self.size + size, self.cost + price * size)

    @property
    def average_price(self) -> Fraction:
        return Fraction(self.cost) / Fraction(self.size)

    def take_profit_price(self, take_profit: Decimal) -> Decimal:
        """The average entry price plus take_profit (0.006 = 0.6%), before fees."""
        return ceil_to(self.average_price * (1 + Fraction(take_profit)), TAKE_PROFIT_DECIMALS)

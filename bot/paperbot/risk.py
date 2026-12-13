"""Liquidation price of a long position with cross margin (Hyperliquid docs, "Liquidations").

    liq_price = price - margin_available / position_size / (1 - l)
    margin_available = account_value - maintenance_margin_required,  l = maintenance margin rate

With account_value = capital + size * price - cost and maintenance = l * size * price,
the current price cancels out:

    liq_price = (cost - capital) / (size * (1 - l))

Fees and funding paid so far lower the capital; the caller passes capital after them.
"""

from decimal import Decimal
from fractions import Fraction


def liquidation_price(
    capital: Decimal | Fraction,
    position_size: Decimal | Fraction,
    position_cost: Decimal | Fraction,
    maintenance_margin_rate: Decimal,
) -> Fraction | None:
    """None when the account cannot be liquidated at any price above zero."""
    if position_size <= 0:
        return None
    price = (Fraction(position_cost) - Fraction(capital)) / (
        Fraction(position_size) * (1 - Fraction(maintenance_margin_rate))
    )
    return price if price > 0 else None

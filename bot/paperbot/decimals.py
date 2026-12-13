"""Decimal helpers. Prices, sizes, money and rates are never floats."""

from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal, localcontext
from fractions import Fraction

# Enough digits for every intermediate result; stored values have at most 18 decimals.
PRECISION = 50


def dec(value: object) -> Decimal:
    """A number from the exchange or the database. Floats are refused: they are not exact."""
    if isinstance(value, bool) or not isinstance(value, str | int | Decimal):
        raise TypeError(f"expected a decimal number as text, got {type(value).__name__}: {value!r}")
    return Decimal(value)


def floor_to(value: Fraction | Decimal, decimals: int) -> Decimal:
    """Round down to a number of decimals, exactly."""
    scaled = Fraction(value) * 10**decimals
    return Decimal(scaled.numerator // scaled.denominator).scaleb(-decimals)


def ceil_to(value: Fraction | Decimal, decimals: int) -> Decimal:
    """Round up to a number of decimals, exactly."""
    scaled = Fraction(value) * 10**decimals
    return Decimal(-(-scaled.numerator // scaled.denominator)).scaleb(-decimals)


def quantize_floor(value: Decimal, exponent: int) -> Decimal:
    """Round down to a power of ten: exponent -3 gives 0.001 steps."""
    with localcontext(prec=PRECISION):
        return value.quantize(Decimal(1).scaleb(exponent), rounding=ROUND_FLOOR)


def rounded(value: Decimal | Fraction, decimals: int) -> Decimal:
    """Round half up, for showing numbers to people. Calculations keep exact values."""
    exact = Fraction(value)
    with localcontext(prec=PRECISION):
        number = Decimal(exact.numerator) / Decimal(exact.denominator)
        return number.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)


def usd(value: Decimal | Fraction) -> str:
    """Money for people: 1,234.56."""
    return f"{rounded(value, 2):,.2f}"


def pct(value: Decimal | Fraction, decimals: int = 1) -> str:
    """A fraction for people: 0.351 -> 35.1%."""
    return f"{rounded(Fraction(value) * 100, decimals):.{decimals}f}%"

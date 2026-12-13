"""What the engine needs from an exchange: public market data and trading rules. Nothing else.

There is no way to place, cancel or sign an order here: all trades are paper trades.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from paperbot.decimals import quantize_floor


class ExchangeUnavailable(Exception):
    """No answer, too many requests or a server error. Worth retrying after a pause."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class ExchangeError(Exception):
    """An answer the engine cannot use. Retrying the same request will not help."""


@dataclass(frozen=True)
class BookLevel:
    price: Decimal
    size: Decimal


@dataclass(frozen=True)
class Book:
    time: datetime
    bids: tuple[BookLevel, ...]
    asks: tuple[BookLevel, ...]


@dataclass(frozen=True)
class Candle:
    open_time: datetime
    close_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal


@dataclass(frozen=True)
class FundingRate:
    time: datetime
    rate: Decimal


@dataclass(frozen=True)
class AssetInfo:
    """The instrument as the exchange describes it now."""

    coin: str
    listed: bool
    size_decimals: int
    max_leverage: int
    oracle_price: Decimal | None
    funding_rate: Decimal | None


@dataclass(frozen=True)
class TradingRules:
    """Order rules of one instrument: how prices and sizes are rounded, the smallest order."""

    size_decimals: int
    price_significant_figures: int
    price_max_decimals: int
    min_order_value: Decimal
    maintenance_margin_rate: Decimal

    def price_exponent(self, price: Decimal) -> int:
        """The step of a valid price near this one, as a power of ten (-3 means 0.001)."""
        exponent = price.adjusted() - (self.price_significant_figures - 1)
        # Whole numbers are always valid prices, and there is a limit on decimals.
        return max(min(exponent, 0), -self.price_max_decimals)

    def price_floor(self, price: Decimal) -> Decimal:
        """The highest valid price at or below this one."""
        return quantize_floor(price, self.price_exponent(price))

    def price_above(self, price: Decimal) -> Decimal:
        """The next valid price above a valid price."""
        return self.price_floor(price + Decimal(1).scaleb(self.price_exponent(price)))

    def price_below(self, price: Decimal) -> Decimal:
        """The next valid price below a valid price."""
        return self.price_floor(price - Decimal(1).scaleb(-self.price_max_decimals))


class MarketData(Protocol):
    """Public data of one exchange. A second exchange would be another class with these methods."""

    def asset_info(self, coin: str) -> AssetInfo | None:
        """None when the exchange does not know the instrument at all."""
        ...

    def trading_rules(self, asset: AssetInfo) -> TradingRules: ...

    def book(self, coin: str) -> Book: ...

    def candles(self, coin: str, interval: str, start: datetime, end: datetime) -> list[Candle]: ...

    def funding_history(self, coin: str, start: datetime, end: datetime) -> list[FundingRate]: ...

"""The invented stress data set. Every price here is made up; it is labelled that way wherever it is shown.

Eight flat candles at 100, so the cycle enters at a round price (100.05 with slippage). Then a fall without
a single bounce through 65 and 50 to 40 over 7 days, and a slow, steady return to 100 over 30 days.
Funding: the exchange's base rate of 0.00125% every hour (Hyperliquid docs, "Funding").
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fractions import Fraction

from paperbot.dataset import Dataset
from paperbot.decimals import rounded
from paperbot.exchange import Candle, FundingRate

START = datetime(2026, 1, 5, tzinfo=UTC)
STEP = timedelta(minutes=15)
FLAT_CANDLES = 8
FALL_CANDLES = 7 * 96
RETURN_CANDLES = 30 * 96
BASE_FUNDING_RATE = Decimal("0.0000125")


def _price(start: int, end: int, step: int, steps: int) -> Decimal:
    """A straight line from start to end, rounded to 3 decimals: a valid HYPE price."""
    return rounded(Fraction(start) + Fraction(end - start) * step / steps, 3).normalize()


def _candle(index: int, open_price: Decimal, close_price: Decimal) -> Candle:
    open_time = START + STEP * index
    return Candle(
        open_time=open_time,
        close_time=open_time + STEP - timedelta(milliseconds=1),
        open=open_price,
        high=max(open_price, close_price),
        low=min(open_price, close_price),
        close=close_price,
        volume=Decimal(0),
    )


def make() -> Dataset:
    prices = [Decimal(100)] * FLAT_CANDLES
    prices += [_price(100, 40, step, FALL_CANDLES) for step in range(1, FALL_CANDLES + 1)]
    prices += [_price(40, 100, step, RETURN_CANDLES) for step in range(1, RETURN_CANDLES + 1)]
    candles = [_candle(i, prices[i - 1] if i else prices[0], price) for i, price in enumerate(prices)]
    hours = int((candles[-1].close_time - START) / timedelta(hours=1)) + 1
    funding = [FundingRate(START + timedelta(hours=hour), BASE_FUNDING_RATE) for hour in range(hours)]
    return Dataset(
        coin="HYPE",
        interval="15m",
        downloaded_at=START,
        size_decimals=2,
        max_leverage=10,
        candles=candles,
        funding=funding,
        source="invented for the stress test: not market data",
    )

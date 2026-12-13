"""Paper fills: how a market or limit order would have filled, from public market data.

Pure arithmetic, no database. The rules are in docs/contract.md ("Market orders", "Limit orders", "Replay").
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from fractions import Fraction

from paperbot.decimals import ceil_to, floor_to
from paperbot.exchange import Book, BookLevel, Candle

# Stored values have at most 18 decimals; a fill price that needs more is truncated.
STORED_DECIMALS = 18
# Replay prices with slippage are rounded to 8 decimals, against the bot.
REPLAY_PRICE_DECIMALS = 8


@dataclass(frozen=True)
class MarketFill:
    """A market order walked through the book: the levels it took and what it paid or got."""

    taken: tuple[BookLevel, ...]

    @property
    def size(self) -> Decimal:
        return sum((level.size for level in self.taken), Decimal(0))

    @property
    def notional(self) -> Decimal:
        """The exact sum of price × size over the levels taken."""
        return sum((level.price * level.size for level in self.taken), Decimal(0))

    @property
    def price(self) -> Decimal:
        return average_price(self.notional, self.size)


@dataclass(frozen=True)
class Refused:
    """The order cannot be filled; the reason is for the bot owner."""

    reason: str


def average_price(notional: Decimal, size: Decimal) -> Decimal:
    """notional ÷ size, truncated to 18 decimals: the same in memory, in MySQL and in PHP."""
    return floor_to(Fraction(notional) / Fraction(size), STORED_DECIMALS)


def buy_with_budget(book: Book, budget: Fraction | Decimal, size_decimals: int) -> MarketFill | Refused:
    """Buy from the best ask up, never spending more than the budget.

    At each level take its whole size, or as much as the rest of the budget buys (rounded down to the
    size step) and stop there.
    """
    if not book.asks:
        return Refused("the order book has no sellers")
    remaining = Fraction(budget)
    taken = []
    for level in book.asks:
        size = min(level.size, floor_to(remaining / Fraction(level.price), size_decimals))
        if size > 0:
            taken.append(BookLevel(level.price, size))
            remaining -= Fraction(level.price * size)
        if size < level.size:
            break
    else:
        # Every level shown was bought out and the budget is not spent.
        step = Decimal(1).scaleb(-size_decimals)
        if remaining >= Fraction(book.asks[-1].price * step):
            return Refused(
                f"not enough volume in the order book: the {len(book.asks)} ask levels shown hold only "
                f"{sum((lvl.size for lvl in book.asks), Decimal(0))} HYPE"
            )
    if not taken:
        return Refused("the budget buys less than the smallest size step")
    return MarketFill(tuple(taken))


def sell_size(book: Book, size: Decimal) -> MarketFill | Refused:
    """Sell `size` from the best bid down. Refused when the bids shown do not hold that much."""
    if not book.bids:
        return Refused("the order book has no buyers")
    available = sum((level.size for level in book.bids), Decimal(0))
    if available < size:
        return Refused(
            f"not enough volume in the order book: selling {size} HYPE needs more than the "
            f"{available} HYPE in the {len(book.bids)} bid levels shown"
        )
    remaining = size
    taken = []
    for level in book.bids:
        part = min(level.size, remaining)
        taken.append(BookLevel(level.price, part))
        remaining -= part
        if remaining == 0:
            break
    return MarketFill(tuple(taken))


def book_went_through(order_price: Decimal, book: Book) -> bool:
    """A limit buy fills when the best ask is below its price: someone sells cheaper than our order."""
    return bool(book.asks) and book.asks[0].price < order_price


def candle_counts_for(order_placed_at: datetime, candle: Candle) -> bool:
    """Only candles that started after the minute the order was placed: earlier lows came before it."""
    placed_minute = order_placed_at.replace(second=0, microsecond=0)
    return candle.open_time >= placed_minute + timedelta(minutes=1)


def candle_went_through(order_price: Decimal, candle: Candle) -> bool:
    """The low was below the order price; a touch is not enough, we might have been last in the queue."""
    return candle.low < order_price


def replay_buy_price(candle_open: Decimal, slippage: Decimal) -> Decimal:
    """Open plus slippage, rounded up: never cheaper than that."""
    return ceil_to(candle_open * (1 + slippage), REPLAY_PRICE_DECIMALS)


def replay_forced_sell_price(trigger_price: Decimal, candle_open: Decimal, slippage: Decimal) -> Decimal:
    """Stop-loss or liquidation in Replay: at the trigger price, or at the open if the candle opened below it,
    minus slippage, rounded down."""
    return floor_to(min(trigger_price, candle_open) * (1 - slippage), REPLAY_PRICE_DECIMALS)


def replay_take_profit_reached(candle_high: Decimal, slippage: Decimal, take_profit_price: Decimal) -> bool:
    return candle_high * (1 - slippage) >= take_profit_price

"""How often the engine asks the exchange, and why that stays under the rate limit.

Hyperliquid docs, "Rate limits": REST requests share 1200 weight per minute per IP.
l2Book weighs 2; other info requests weigh 20, and candleSnapshot adds weight per 60 candles
returned (the docs do not say how much). We read a few recent candles at a time, and count
the worst case: one more full request weight for every started block of 60 candles.
"""

from dataclasses import dataclass

WEIGHT_LIMIT_PER_MINUTE = 1200


@dataclass(frozen=True)
class Poll:
    request: str
    every_seconds: int
    weight: int


CANDLES_PER_READ = 5

POLLS = (
    Poll("l2Book", every_seconds=2, weight=2),
    # 1-minute candles: base weight 20, plus 20 for the started block of 60 candles.
    Poll("candleSnapshot", every_seconds=10, weight=20 + 20 * -(-CANDLES_PER_READ // 60)),
    # Oracle price, funding rate, leverage limit and listing.
    Poll("metaAndAssetCtxs", every_seconds=60, weight=20),
)


def weight_per_minute() -> int:
    return sum(poll.weight * (60 // poll.every_seconds) for poll in POLLS)

"""The Replay data set: the last closed 15-minute candles and the hourly funding of the same period.

The newest candle in an exchange answer is usually still open; only closed candles are kept.
Numbers are stored as text, exactly as the exchange sent them.
"""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from paperbot.clock import from_ms, to_ms
from paperbot.decimals import dec
from paperbot.exchange import Candle, FundingRate, MarketData

INTERVAL = "15m"
INTERVAL_LENGTH = timedelta(minutes=15)
# The exchange returns at most 5000 candles per request, and only the most recent ones.
CANDLE_COUNT = 5000


@dataclass(frozen=True)
class Dataset:
    coin: str
    interval: str
    downloaded_at: datetime
    # The instrument's rules on the day of download: Replay has no other source for them.
    size_decimals: int
    max_leverage: int
    candles: list[Candle]
    funding: list[FundingRate]
    source: str = "Hyperliquid public API: candleSnapshot, fundingHistory and metaAndAssetCtxs"


def closed_candles(candles: list[Candle], now: datetime) -> list[Candle]:
    return [candle for candle in candles if candle.close_time < now]


def download(market: MarketData, coin: str, now: datetime, count: int = CANDLE_COUNT) -> Dataset:
    asset = market.asset_info(coin)
    if asset is None:
        raise ValueError(f"the exchange does not list {coin}")
    # End just before the candle that is still open, so the answer holds `count` closed candles.
    interval_ms = INTERVAL_LENGTH // timedelta(milliseconds=1)
    current_open = from_ms(to_ms(now) // interval_ms * interval_ms)
    end = current_open - timedelta(milliseconds=1)
    start = current_open - INTERVAL_LENGTH * count
    candles = closed_candles(market.candles(coin, INTERVAL, start, end), now)[-count:]
    funding = market.funding_history(coin, candles[0].open_time, candles[-1].close_time) if candles else []
    return Dataset(coin, INTERVAL, now, asset.size_decimals, asset.max_leverage, candles, funding)


def save(dataset: Dataset, path: Path) -> None:
    data = {
        "coin": dataset.coin,
        "interval": dataset.interval,
        "source": dataset.source,
        "downloaded_at": dataset.downloaded_at.isoformat(),
        "size_decimals": dataset.size_decimals,
        "max_leverage": dataset.max_leverage,
        "candles": [
            {
                "t": to_ms(c.open_time),
                "T": to_ms(c.close_time),
                "o": str(c.open),
                "h": str(c.high),
                "l": str(c.low),
                "c": str(c.close),
                "v": str(c.volume),
            }
            for c in dataset.candles
        ],
        "funding": [{"time": to_ms(f.time), "rate": str(f.rate)} for f in dataset.funding],
    }
    path.write_text(json.dumps(data, indent=1) + "\n")


def load(path: Path) -> Dataset:
    data: dict[str, Any] = json.loads(path.read_text())
    return Dataset(
        coin=data["coin"],
        interval=data["interval"],
        downloaded_at=datetime.fromisoformat(data["downloaded_at"]),
        size_decimals=int(data["size_decimals"]),
        max_leverage=int(data["max_leverage"]),
        candles=[
            Candle(from_ms(c["t"]), from_ms(c["T"]), dec(c["o"]), dec(c["h"]), dec(c["l"]), dec(c["c"]), dec(c["v"]))
            for c in data["candles"]
        ],
        funding=[FundingRate(from_ms(f["time"]), dec(f["rate"])) for f in data["funding"]],
        source=data["source"],
    )

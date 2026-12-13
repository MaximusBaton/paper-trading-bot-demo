"""Hyperliquid public market data. Every request goes to the public /info endpoint, without keys.

This module cannot send orders: it knows only INFO_URL and only reads.
Rules below are from the Hyperliquid docs (checked Dec 13, 2026):
- prices: at most 5 significant figures and at most 6 - szDecimals decimals (perpetuals);
- sizes: rounded to szDecimals from meta;
- smallest order: 10 USDC ("MinTradeNtl: Order must have minimum value of $10");
- maintenance margin: half of the initial margin at the maximum leverage.
"""

import json
from datetime import datetime
from decimal import Decimal
from typing import Any

import httpx

from paperbot.clock import from_ms, to_ms
from paperbot.decimals import dec
from paperbot.exchange import (
    AssetInfo,
    Book,
    BookLevel,
    Candle,
    ExchangeError,
    ExchangeUnavailable,
    FundingRate,
    TradingRules,
)

INFO_URL = "https://api.hyperliquid.xyz/info"
TIMEOUT_SECONDS = 10
# fundingHistory returns at most this many records per request.
FUNDING_PAGE_SIZE = 500

PRICE_SIGNIFICANT_FIGURES = 5
PERP_MAX_DECIMALS = 6
MIN_ORDER_VALUE = Decimal("10")
# An answer of another shape than documented: a failure like no answer, never a crash (T07).
UNEXPECTED_ANSWER = (KeyError, IndexError, TypeError, ValueError, ArithmeticError)


class HyperliquidInfo:
    """Read-only client of the public /info endpoint."""

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._http = httpx.Client(transport=transport, timeout=TIMEOUT_SECONDS)

    def asset_info(self, coin: str) -> AssetInfo | None:
        try:
            meta, contexts = self._info({"type": "metaAndAssetCtxs"})
            for asset, context in zip(meta["universe"], contexts, strict=True):
                if asset["name"] == coin:
                    return AssetInfo(
                        coin=coin,
                        listed=not asset.get("isDelisted", False),
                        size_decimals=int(asset["szDecimals"]),
                        max_leverage=int(asset["maxLeverage"]),
                        oracle_price=_optional_dec(context.get("oraclePx")),
                        funding_rate=_optional_dec(context.get("funding")),
                    )
            return None
        except UNEXPECTED_ANSWER as error:
            raise ExchangeError(f"unexpected answer: {type(error).__name__} {error}") from error

    def trading_rules(self, asset: AssetInfo) -> TradingRules:
        return rules_for(asset)

    def book(self, coin: str) -> Book:
        try:
            data = self._info({"type": "l2Book", "coin": coin})
            bids, asks = data["levels"]
            return Book(
                time=from_ms(int(data["time"])),
                bids=tuple(BookLevel(dec(level["px"]), dec(level["sz"])) for level in bids),
                asks=tuple(BookLevel(dec(level["px"]), dec(level["sz"])) for level in asks),
            )
        except UNEXPECTED_ANSWER as error:
            raise ExchangeError(f"unexpected answer: {type(error).__name__} {error}") from error

    def candles(self, coin: str, interval: str, start: datetime, end: datetime) -> list[Candle]:
        try:
            request = {"coin": coin, "interval": interval, "startTime": to_ms(start), "endTime": to_ms(end)}
            rows = self._info({"type": "candleSnapshot", "req": request})
            return [
                Candle(
                    open_time=from_ms(int(row["t"])),
                    close_time=from_ms(int(row["T"])),
                    open=dec(row["o"]),
                    high=dec(row["h"]),
                    low=dec(row["l"]),
                    close=dec(row["c"]),
                    volume=dec(row["v"]),
                )
                for row in rows
            ]
        except UNEXPECTED_ANSWER as error:
            raise ExchangeError(f"unexpected answer: {type(error).__name__} {error}") from error

    def funding_history(self, coin: str, start: datetime, end: datetime) -> list[FundingRate]:
        """All hourly rates from start to end, reading page after page."""
        try:
            rates: list[FundingRate] = []
            page_start = to_ms(start)
            while True:
                body = {"type": "fundingHistory", "coin": coin, "startTime": page_start, "endTime": to_ms(end)}
                rows = self._info(body)
                rates += [FundingRate(from_ms(int(row["time"])), dec(row["fundingRate"])) for row in rows]
                if len(rows) < FUNDING_PAGE_SIZE:
                    return rates
                page_start = int(rows[-1]["time"]) + 1
        except UNEXPECTED_ANSWER as error:
            raise ExchangeError(f"unexpected answer: {type(error).__name__} {error}") from error

    def _info(self, body: dict[str, Any]) -> Any:
        """The answer to one request. Anything but a readable answer is an exchange failure."""
        try:
            response = self._http.post(INFO_URL, json=body)
        except httpx.TransportError as error:
            raise ExchangeUnavailable(f"no connection: {type(error).__name__}") from error
        if response.status_code == 429:
            raise ExchangeUnavailable("too many requests (HTTP 429)")
        if response.status_code >= 500:
            raise ExchangeUnavailable(f"server error (HTTP {response.status_code})")
        if response.status_code != 200:
            raise ExchangeError(f"unexpected answer (HTTP {response.status_code}) to {body['type']}")
        try:
            # Numbers without quotes would become Decimal too: never float.
            return json.loads(response.content, parse_float=Decimal)
        except ValueError as error:
            raise ExchangeError(f"unreadable answer to {body['type']}") from error


def rules_for(asset: AssetInfo) -> TradingRules:
    """Hyperliquid's order rules for one perpetual (see the top of this file)."""
    return TradingRules(
        size_decimals=asset.size_decimals,
        price_significant_figures=PRICE_SIGNIFICANT_FIGURES,
        price_max_decimals=PERP_MAX_DECIMALS - asset.size_decimals,
        min_order_value=MIN_ORDER_VALUE,
        maintenance_margin_rate=Decimal(1) / (2 * asset.max_leverage),
    )


def _optional_dec(value: object) -> Decimal | None:
    return None if value is None else dec(value)

"""Market data from Hyperliquid, read from saved real answers (recorded Dec 13, 2026)."""

import inspect
import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from paperbot import dataset, hyperliquid
from paperbot.decimals import dec
from paperbot.exchange import ExchangeError, ExchangeUnavailable, MarketData
from paperbot.health import ExchangeHealth
from paperbot.hyperliquid import INFO_URL, HyperliquidInfo
from paperbot.polling import POLLS, WEIGHT_LIMIT_PER_MINUTE, weight_per_minute
from tests import recorded
from tests.common import NOW

MARKET = "market.json"
DOWNLOAD = "dataset-download.json"


def client(changes: dict[str, Any] | None = None) -> HyperliquidInfo:
    return HyperliquidInfo(transport=recorded.transport(MARKET, changes))


def floats_in(value: object) -> list[object]:
    if isinstance(value, float):
        return [value]
    if isinstance(value, dict):
        return [f for v in value.values() for f in floats_in(v)]
    if isinstance(value, list | tuple):
        return [f for v in value for f in floats_in(v)]
    if hasattr(value, "__dataclass_fields__"):
        return floats_in(list(vars(value).values()))
    return []


def test_prices_sizes_and_rates_from_the_exchange_are_read_as_decimals_never_floats() -> None:
    now = recorded.recorded_at(MARKET)
    exchange = client()
    asset = exchange.asset_info("HYPE")
    book = exchange.book("HYPE")
    candles = exchange.candles("HYPE", "1m", now - timedelta(minutes=5), now)
    assert asset is not None
    assert isinstance(asset.oracle_price, Decimal)
    assert isinstance(book.asks[0].price, Decimal) and isinstance(book.asks[0].size, Decimal)
    assert isinstance(candles[0].low, Decimal)
    assert floats_in([asset, book, candles]) == []
    # The answer as saved: 61.425 stays 61.425, with no binary rounding.
    assert str(book.bids[0].price) == recorded.response(MARKET, "l2Book")["levels"][0][0]["px"]


def test_a_number_sent_without_quotes_still_becomes_a_decimal() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=b'{"coin": "HYPE", "time": 1797192301004, "levels": [[{"px": 61.425, "sz": "1", "n": 1}], []]}'
        )

    book = HyperliquidInfo(transport=httpx.MockTransport(answer)).book("HYPE")
    assert book.bids[0].price == Decimal("61.425")
    with pytest.raises(TypeError):
        dec(61.425)


def test_leverage_limit_size_decimals_and_listing_come_from_exchange_metadata() -> None:
    exchange = client()
    asset = exchange.asset_info("HYPE")
    assert asset is not None
    assert (asset.listed, asset.max_leverage, asset.size_decimals) == (True, 10, 2)
    rules = exchange.trading_rules(asset)
    assert rules.price_max_decimals == 4
    assert rules.maintenance_margin_rate == Decimal("0.05")
    assert rules.min_order_value == Decimal("10")
    # A real delisted instrument in the same answer.
    matic = exchange.asset_info("MATIC")
    assert matic is not None and matic.listed is False
    assert exchange.asset_info("NO-SUCH-COIN") is None


def test_t21_a_lower_leverage_limit_or_a_removed_hype_is_seen_in_the_metadata() -> None:
    meta, contexts = recorded.response(MARKET, "metaAndAssetCtxs")
    lowered = json.loads(json.dumps(meta))
    hype = next(asset for asset in lowered["universe"] if asset["name"] == "HYPE")
    hype["maxLeverage"] = 5
    asset = client({"metaAndAssetCtxs": [lowered, contexts]}).asset_info("HYPE")
    assert asset is not None and asset.max_leverage == 5

    hype["isDelisted"] = True
    asset = client({"metaAndAssetCtxs": [lowered, contexts]}).asset_info("HYPE")
    assert asset is not None and asset.listed is False


def test_the_oracle_price_comes_from_asset_contexts() -> None:
    meta, contexts = recorded.response(MARKET, "metaAndAssetCtxs")
    index = [asset["name"] for asset in meta["universe"]].index("HYPE")
    asset = client().asset_info("HYPE")
    assert asset is not None
    assert asset.oracle_price == Decimal(contexts[index]["oraclePx"])
    assert asset.funding_rate == Decimal(contexts[index]["funding"])


def test_book_every_2s_and_candles_every_10s_stay_under_the_exchange_rate_limit() -> None:
    every = {poll.request: poll.every_seconds for poll in POLLS}
    assert every["l2Book"] == 2
    assert every["candleSnapshot"] == 10
    assert every["fundingHistory"] == 3600
    # 30 * 2 + 6 * 40 + 1 * 20 + 1 * 40 = 360 of 1200, counting the unknown surcharges at their worst.
    assert weight_per_minute() == 360
    assert weight_per_minute() <= WEIGHT_LIMIT_PER_MINUTE


def test_replay_dataset_keeps_only_closed_candles() -> None:
    now = recorded.recorded_at(MARKET)
    candles = client().candles("HYPE", "15m", now - timedelta(hours=2), now)
    # The newest candle in the real answer is still open at the time of recording.
    assert candles[-1].close_time >= now
    closed = dataset.closed_candles(candles, now)
    assert closed == candles[:-1]
    assert all(candle.close_time < now for candle in closed)


def test_loader_saves_last_5000_closed_15_minute_candles_and_funding_for_same_period_page_by_page(
    tmp_path: Path,
) -> None:
    now = recorded.recorded_at(DOWNLOAD)
    data = dataset.download(HyperliquidInfo(transport=recorded.transport(DOWNLOAD, also=MARKET)), "HYPE", now)
    assert (data.size_decimals, data.max_leverage) == (2, 10)
    assert len(data.candles) == 5000
    assert all(candle.close_time < now for candle in data.candles)
    steps = {b.open_time - a.open_time for a, b in zip(data.candles, data.candles[1:], strict=False)}
    assert steps == {timedelta(minutes=15)}
    # The exchange gives at most 500 rates per request: three requests for about 52 days.
    funding_requests = [e for e in recorded.load(DOWNLOAD)["exchanges"] if e["request"]["type"] == "fundingHistory"]
    assert [len(e["response"]) for e in funding_requests] == [500, 500, 250]
    times = [rate.time for rate in data.funding]
    assert len(times) == len(set(times)) == 1250
    assert data.candles[0].open_time <= times[0] and times[-1] <= data.candles[-1].close_time

    path = tmp_path / "hype-15m.json"
    dataset.save(data, path)
    assert dataset.load(path) == data


def failing(status: int | None) -> HyperliquidInfo:
    def answer(request: httpx.Request) -> httpx.Response:
        if status is None:
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(status, json={})

    return HyperliquidInfo(transport=httpx.MockTransport(answer))


@pytest.mark.parametrize("status", [None, 429, 500, 502])
def test_t07_no_connection_too_many_requests_and_server_errors_are_worth_retrying(status: int | None) -> None:
    with pytest.raises(ExchangeUnavailable):
        failing(status).book("HYPE")


def test_t07_other_unexpected_answers_are_errors_not_retries() -> None:
    with pytest.raises(ExchangeError):
        failing(400).book("HYPE")


@pytest.mark.parametrize(
    ("request_type", "answer"),
    [
        ("l2Book", {"levels": 5}),
        ("l2Book", {"time": 1, "levels": [[{"px": "1"}], []]}),
        ("candleSnapshot", [{"t": "soon"}]),
        ("fundingHistory", [{}]),
        ("metaAndAssetCtxs", [{"universe": None}, []]),
        ("metaAndAssetCtxs", "maintenance"),
    ],
)
def test_t07_an_answer_in_an_unexpected_shape_is_an_exchange_error_not_a_crash(request_type: str, answer: Any) -> None:
    exchange = client({request_type: answer})
    with pytest.raises(ExchangeError, match="unexpected answer"):
        if request_type == "l2Book":
            exchange.book("HYPE")
        elif request_type == "candleSnapshot":
            exchange.candles("HYPE", "1m", NOW - timedelta(minutes=5), NOW)
        elif request_type == "fundingHistory":
            exchange.funding_history("HYPE", NOW - timedelta(hours=1), NOW)
        else:
            exchange.asset_info("HYPE")


def test_t07_after_each_exchange_failure_the_bot_waits_longer_up_to_a_cap() -> None:
    health = ExchangeHealth()
    pauses = []
    for _ in range(8):
        health.failure(NOW, "too many requests (HTTP 429)")
        pauses.append(int(health.pause.total_seconds()))
    assert pauses == [2, 4, 8, 16, 32, 60, 60, 60]
    health.success(NOW)
    assert health.pause == timedelta(0)


def test_t07_the_pause_stays_at_60_seconds_after_thousands_of_failures_in_a_row() -> None:
    # 5000 failures at 60 s each is more than three days of an unavailable exchange.
    health = ExchangeHealth()
    for _ in range(5000):
        health.failure(NOW, "no connection: ConnectError")
    assert health.pause == timedelta(seconds=60)


def test_t07_a_series_of_failures_gives_one_failure_event_and_one_recovery_event() -> None:
    health = ExchangeHealth()
    events = []
    for second in range(100):
        events += health.failure(NOW + timedelta(seconds=second), "no connection: ConnectError")
    events += health.success(NOW + timedelta(minutes=5))
    events += health.success(NOW + timedelta(minutes=6))
    assert [event.type for event in events] == ["exchange_unavailable", "exchange_recovered"]
    assert events[1].message == "Market data is back after 5 minutes."
    assert events[1].details["failed_requests"] == "100"
    # Words for the bot owner, without technical codes; the code stays in the details.
    assert "429" not in events[0].message and "HTTP" not in events[0].message


def test_exchange_client_can_only_reach_the_public_info_endpoint() -> None:
    urls: set[str] = set()

    def answer(request: httpx.Request) -> httpx.Response:
        urls.add(str(request.url))
        return recorded.transport(MARKET).handle_request(request)

    now = recorded.recorded_at(MARKET)
    exchange = HyperliquidInfo(transport=httpx.MockTransport(answer))
    asset = exchange.asset_info("HYPE")
    assert asset is not None
    exchange.book("HYPE")
    exchange.candles("HYPE", "1m", now - timedelta(minutes=5), now)
    assert urls == {INFO_URL} == {"https://api.hyperliquid.xyz/info"}

    # The interface has only reading methods, and the module knows no other address.
    readers = {"asset_info", "trading_rules", "book", "candles", "funding_history"}
    assert {name for name in vars(MarketData) if not name.startswith("_")} == readers
    assert {name for name in vars(HyperliquidInfo) if not name.startswith("_")} == readers
    source = inspect.getsource(hyperliquid)
    assert source.count("https://") == 1
    for word in ("/exchange", "signature", "private_key", "secret", "api_key", "wallet"):
        assert word not in source.lower()


def test_tests_cannot_reach_the_real_exchange() -> None:
    with pytest.raises(RuntimeError, match="tests may not use the network"):
        HyperliquidInfo().book("HYPE")

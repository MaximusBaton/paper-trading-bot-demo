"""Records real Hyperliquid answers for the tests. Run by hand, never by the test suite:

docker compose run --rm -e PYTHONPATH=/app bot-tests python tests/fixtures/record.py
"""

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx

from paperbot import dataset
from paperbot.clock import SystemClock
from paperbot.hyperliquid import HyperliquidInfo

HERE = Path(__file__).parent
COIN = "HYPE"


class Recorder(httpx.BaseTransport):
    def __init__(self) -> None:
        self.real = httpx.HTTPTransport()
        self.exchanges: list[dict[str, Any]] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = self.real.handle_request(request)
        content = response.read()
        # json.loads without parse_float: if the exchange ever sent a bare decimal number,
        # it would show up here as a float and the check below would stop the recording.
        answer = json.loads(content)
        assert "float" not in json.dumps(_types(answer)), "the exchange sent a number without quotes"
        self.exchanges.append({"request": json.loads(request.content), "response": answer})
        return httpx.Response(response.status_code, headers=response.headers, content=content)


def _types(value: Any) -> Any:
    if isinstance(value, dict):
        return [_types(v) for v in value.values()]
    if isinstance(value, list):
        return [_types(v) for v in value]
    return type(value).__name__


def save(name: str, recorder: Recorder, now: str) -> None:
    data = {"recorded_at": now, "exchanges": recorder.exchanges}
    (HERE / name).write_text(json.dumps(data, separators=(",", ":")) + "\n")
    print(f"{name}: {len(recorder.exchanges)} answers")


def main() -> None:
    now = SystemClock().now()

    market = Recorder()
    client = HyperliquidInfo(transport=market)
    client.asset_info(COIN)
    client.book(COIN)
    client.candles(COIN, "1m", now - timedelta(minutes=5), now)
    client.candles(COIN, "15m", now - timedelta(hours=2), now)
    save("market.json", market, now.isoformat())

    download = Recorder()
    dataset.download(HyperliquidInfo(transport=download), COIN, now)
    save("dataset-download.json", download, now.isoformat())


if __name__ == "__main__":
    main()

"""Saved real exchange answers. Tests answer requests from these files instead of the network."""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / name).read_text())
    return data


def recorded_at(name: str) -> datetime:
    return datetime.fromisoformat(load(name)["recorded_at"])


def transport(name: str, changes: dict[str, Any] | None = None, also: str | None = None) -> httpx.MockTransport:
    """Answers each request with the saved answer to the same request.

    `changes` replaces an answer by request type, for situations the real exchange did not show
    on the day of recording (an instrument removed, a lower leverage limit). `also` adds the answers
    of a second recording made at the same time.
    """
    exchanges = load(name)["exchanges"] + (load(also)["exchanges"] if also else [])

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if changes and body["type"] in changes:
            return httpx.Response(200, json=changes[body["type"]])
        for exchange in exchanges:
            if exchange["request"] == body:
                return httpx.Response(200, json=exchange["response"])
        raise AssertionError(f"no saved answer for {body}")

    return httpx.MockTransport(answer)


def response(name: str, request_type: str) -> Any:
    """The first saved answer to a request of this type, to change it for a test."""
    for exchange in load(name)["exchanges"]:
        if exchange["request"]["type"] == request_type:
            return exchange["response"]
    raise AssertionError(f"no saved {request_type} in {name}")

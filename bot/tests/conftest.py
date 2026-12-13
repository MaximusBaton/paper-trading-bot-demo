"""Shared test setup. The network is closed in tests: only the MySQL test database is reachable."""

import os
import socket
from collections.abc import Iterator
from typing import Any

import pytest

from paperbot import db
from paperbot.db import Connection


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any connection other than to the test database fails the test."""
    database = (os.environ.get("DB_HOST", ""), int(os.environ.get("DB_PORT", "3306")))
    real_getaddrinfo = socket.getaddrinfo
    real_connect = socket.socket.connect

    def getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
        if (host, port) != database:
            raise RuntimeError(f"tests may not use the network: {host}:{port}")
        return real_getaddrinfo(host, port, *args, **kwargs)

    def connect(self: socket.socket, address: Any) -> None:
        if not isinstance(address, tuple) or address[1] != database[1]:
            raise RuntimeError(f"tests may not use the network: {address}")
        real_connect(self, address)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(socket.socket, "connect", connect)


def _test_database() -> str:
    name = os.environ["DB_DATABASE"]
    # The suite writes test data: never run it against the real database.
    assert name.endswith("_test"), f"tests run only on a *_test database, not on {name}"
    return name


@pytest.fixture
def engine_db() -> Iterator[Connection]:
    """The engine's own MySQL user, with only the rights it has in production."""
    connection = db.connect(database=_test_database())
    yield connection
    connection.close()


@pytest.fixture
def admin_db() -> Iterator[Connection]:
    """The admin panel's user: prepares test data the engine is not allowed to write."""
    connection = db.connect(
        database=_test_database(),
        user=os.environ["TEST_ADMIN_DB_USERNAME"],
        password=os.environ["TEST_ADMIN_DB_PASSWORD"],
    )
    yield connection
    connection.close()

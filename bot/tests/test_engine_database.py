"""The live engine on the MySQL test database: one copy only (T04), and MySQL going away (g)."""

import time
from collections.abc import Callable, Iterator
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest

from paperbot import db
from paperbot.__main__ import run_live
from paperbot.clock import FixedClock
from paperbot.db import Connection
from paperbot.engine import LOCK_NAME, Engine, SecondCopy
from paperbot.store import ACCOUNT_TABLES, DbStore
from paperbot.trader import Trader
from tests.conftest import _test_database
from tests.test_engine import T0, FakeMarket


def connect() -> Connection:
    return db.connect(database=_test_database())


def one(cursor: Any) -> dict[str, Any]:
    row: dict[str, Any] | None = cursor.fetchone()
    assert row is not None
    return row


@pytest.fixture
def clean_live(admin_db: Connection) -> Iterator[None]:
    """The live account of the test database without rows, before and after."""

    def clean() -> None:
        with admin_db.cursor() as cursor:
            for table in ACCOUNT_TABLES:
                cursor.execute(f"DELETE FROM {table} WHERE account = 'live'")
        admin_db.commit()

    clean()
    yield
    clean()


def test_t04_62_mysql_lets_only_one_engine_hold_the_live_account(clean_live: None) -> None:
    first, second = DbStore(connect()), DbStore(connect())
    clock = FixedClock(T0)
    Engine(first, FakeMarket(clock), clock).start()
    with pytest.raises(SecondCopy):
        Engine(second, FakeMarket(clock), clock).start()

    # The lock goes with the first engine's connection: a new copy may start then.
    first.connection.close()
    # MySQL notices the closed connection a moment later.
    for _ in range(50):
        if second.lock(LOCK_NAME):
            break
        time.sleep(0.1)
    else:
        pytest.fail("the lock was not released after the first engine's connection closed")
    second.connection.close()


def test_t04_62_the_run_command_of_a_second_copy_writes_an_event_and_exits_with_1(
    clean_live: None, admin_db: Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    first = DbStore(connect())
    clock = FixedClock(T0)
    Engine(first, FakeMarket(clock), clock).start()

    assert run_live() == 1

    assert "A second copy of the engine was started and stopped at once" in capsys.readouterr().err
    with admin_db.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) AS n FROM events WHERE account = 'live' AND type = 'second_copy'")
        assert one(cursor)["n"] == 1
    admin_db.commit()
    first.connection.close()


def test_t18_a_command_added_by_the_admin_panel_is_handled_on_mysql(clean_live: None, admin_db: Connection) -> None:
    with admin_db.cursor() as cursor:
        cursor.execute("DELETE FROM bot_commands")
        cursor.execute(
            "INSERT INTO bot_commands (command, requested_by, status, requested_at) "
            "VALUES ('pause', 'admin@example.com', 'requested', UTC_TIMESTAMP(3))"
        )
    admin_db.commit()
    store = DbStore(connect())
    clock = FixedClock(T0)
    engine = Engine(store, FakeMarket(clock), clock)
    engine.start()
    engine.tick()

    with admin_db.cursor() as cursor:
        cursor.execute("SELECT status, result FROM bot_commands")
        row = one(cursor)
        cursor.execute("DELETE FROM bot_commands")
    admin_db.commit()
    assert row["status"] == "done"
    assert row["result"].startswith("paused")
    store.connection.close()


def test_g_mysql_going_away_mid_pass_reconnects_and_writes_nothing_twice(
    clean_live: None,
    admin_db: Connection,
    engine_db: Connection,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    store = DbStore(connect(), connect=connect)
    clock = FixedClock(T0)
    market = FakeMarket(clock)
    engine = Engine(store, market, clock)

    def kill() -> None:
        # The same MySQL user may end its own connections, as a MySQL restart would.
        with store.connection.cursor() as cursor:
            cursor.execute("SELECT CONNECTION_ID() AS id")
            connection_id = one(cursor)["id"]
        with engine_db.cursor() as cursor:
            cursor.execute("KILL %s", [connection_id])

    # The connection dies in the middle of the pass that fills level 1: after the fill is written, before commit.
    real = Trader.fill_grid_order
    killed = {"done": False}

    def fill_then_lose_mysql(self: Trader, *args: object, **kwargs: object) -> None:
        real(self, *args, **kwargs)  # type: ignore[arg-type]
        if not killed["done"]:
            killed["done"] = True
            kill()

    monkeypatch.setattr(Trader, "fill_grid_order", fill_then_lose_mysql)
    level: dict[str, Decimal] = {}

    def remember_level() -> None:
        assert engine.trader is not None and engine.trader.cycle is not None
        level["price"] = engine.trader.cycle.open_orders[0].price

    steps: list[Callable[[], None]] = [
        lambda: None,
        remember_level,
        lambda: market.set(level["price"] - Decimal("0.01")),
        *[lambda: None] * 6,
    ]

    def should_stop() -> bool:
        if not steps:
            return True
        steps.pop(0)()
        return False

    engine.run(should_stop, sleep=lambda seconds: clock.advance(timedelta(seconds=max(seconds, 2))))

    assert killed["done"]
    assert "MySQL is back: state read again" in capsys.readouterr().err
    with admin_db.cursor() as cursor:
        cursor.execute("SELECT orders.level, COUNT(*) AS n FROM fills JOIN orders ON orders.id = fills.order_id "
                       "WHERE fills.account = 'live' GROUP BY orders.level ORDER BY orders.level")  # fmt: skip
        assert [(row["level"], row["n"]) for row in cursor.fetchall()] == [(0, 1), (1, 1)]
        cursor.execute("SELECT SUM(amount) AS total FROM ledger_entries WHERE account = 'live'")
        total = one(cursor)["total"]
        cursor.execute("SELECT balance_after FROM ledger_entries WHERE account = 'live' ORDER BY id DESC LIMIT 1")
        assert one(cursor)["balance_after"] == Decimal(10000) + total
        cursor.execute("SELECT status FROM engine_state WHERE account = 'live'")
        assert one(cursor)["status"] == "stopped"
    admin_db.commit()
    store.connection.close()


def test_numbers_read_back_from_mysql_are_the_same_without_trailing_zeros() -> None:
    assert str(DbStore._read("fills", "size", Decimal("2.990000000000000000"))) == "2.99"
    assert str(DbStore._read("fills", "price", Decimal("100.000000000000000000"))) == "100"
    assert DbStore._read("fills", "price", Decimal("0E-18")) == 0

"""Where the engine writes: MySQL in production, memory in tests. The same rows either way.

Rows are plain dicts with column names from docs/contract.md. Callers decide when to commit.
"""

import contextlib
import copy
import json
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Protocol

from paperbot.db import Connection

# The engine's tables, children first: the order in which an account's rows are deleted.
ACCOUNT_TABLES = (
    "equity_points",
    "events",
    "decisions",
    "ledger_entries",
    "funding_payments",
    "fills",
    "orders",
    "cycles",
    "candles",
    "engine_state",
)
# JSON columns by table: the same name may be plain text elsewhere (bot_commands.source is "admin" or "telegram").
JSON_COLUMNS = {"cycles": {"params", "rules"}, "fills": {"source"}, "decisions": {"details"}, "events": {"data"}}
MAX_DECIMALS = 18


class Store(Protocol):
    def insert(self, table: str, row: dict[str, Any]) -> int: ...

    def insert_many(self, table: str, rows: list[dict[str, Any]]) -> None: ...

    def update(self, table: str, row_id: int, changes: dict[str, Any]) -> None: ...

    def replace(self, table: str, row: dict[str, Any]) -> None:
        """Insert or overwrite the row with the same primary key (engine_state: the account)."""
        ...

    def insert_new(self, table: str, rows: list[dict[str, Any]], key: tuple[str, ...]) -> None:
        """Insert the rows whose unique key is not stored yet (candles read twice)."""
        ...

    def rows(
        self, table: str, *, order: str = "id", descending: bool = False, limit: int | None = None, **match: Any
    ) -> list[dict[str, Any]]:
        """Rows where every column in `match` equals its value (None: is empty), in `order`."""
        ...

    def delete_account(self, account: str) -> None: ...

    def commit(self) -> None: ...

    def rollback(self) -> None:
        """Forget everything written since the last commit."""
        ...

    def lock(self, name: str) -> bool:
        """Take a lock that only one process can hold; False when another one holds it (T04)."""
        ...


def checked(value: Any) -> Any:
    """Refuse a number that would not fit the database exactly, instead of letting MySQL round it."""
    if isinstance(value, float):
        raise TypeError(f"float {value!r} where a Decimal is expected")
    if isinstance(value, Decimal) and value.normalize().as_tuple().exponent < -MAX_DECIMALS:  # type: ignore[operator]
        raise ValueError(f"{value} has more than {MAX_DECIMALS} decimals")
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() != UTC.utcoffset(None):
            raise ValueError(f"time {value} is not UTC")
        if value.microsecond % 1000:
            raise ValueError(f"time {value} is more precise than milliseconds")
    return value


def _names(columns: list[str]) -> str:
    """Quoted, because some column names are MySQL words (`interval`)."""
    return ", ".join(f"`{column}`" for column in columns)


def _guard_live(account: str) -> None:
    if account == "live":
        raise ValueError("the live account is never deleted")


class MemoryStore:
    """For tests: tables as lists of rows, ids counted from 1."""

    def __init__(self) -> None:
        self.tables: dict[str, list[dict[str, Any]]] = {}
        self.commits = 0
        # What the last commit saw: a rollback returns to it.
        self.committed: dict[str, list[dict[str, Any]]] = {}
        self.locks: set[str] = set()

    def insert(self, table: str, row: dict[str, Any]) -> int:
        rows = self.tables.setdefault(table, [])
        new = {key: self._value(table, key, value) for key, value in row.items()}
        new["id"] = max((old["id"] for old in rows), default=0) + 1
        rows.append(new)
        return int(new["id"])

    def insert_many(self, table: str, rows: list[dict[str, Any]]) -> None:
        for row in rows:
            self.insert(table, row)

    def update(self, table: str, row_id: int, changes: dict[str, Any]) -> None:
        row = next(row for row in self.tables[table] if row["id"] == row_id)
        row.update({key: self._value(table, key, value) for key, value in changes.items()})

    def replace(self, table: str, row: dict[str, Any]) -> None:
        self.tables[table] = [old for old in self.tables.get(table, []) if old["account"] != row["account"]]
        self.tables[table].append({key: self._value(table, key, value) for key, value in row.items()})

    def delete_account(self, account: str) -> None:
        _guard_live(account)
        for table in ACCOUNT_TABLES:
            self.tables[table] = [row for row in self.tables.get(table, []) if row.get("account") != account]

    def insert_new(self, table: str, rows: list[dict[str, Any]], key: tuple[str, ...]) -> None:
        stored = {tuple(row.get(column) for column in key) for row in self.tables.get(table, [])}
        for row in rows:
            if tuple(row.get(column) for column in key) not in stored:
                self.insert(table, row)
                stored.add(tuple(row.get(column) for column in key))

    def commit(self) -> None:
        self.commits += 1
        self.committed = copy.deepcopy(self.tables)

    def rollback(self) -> None:
        self.tables = copy.deepcopy(self.committed)

    def lock(self, name: str) -> bool:
        if name in self.locks:
            return False
        self.locks.add(name)
        return True

    def rows(
        self, table: str, *, order: str = "id", descending: bool = False, limit: int | None = None, **match: Any
    ) -> list[dict[str, Any]]:
        found = [dict(row) for row in self.tables.get(table, []) if all(row.get(k) == v for k, v in match.items())]
        if found and order in found[0]:
            found.sort(key=lambda row: row[order], reverse=descending)
        return found if limit is None else found[:limit]

    @staticmethod
    def _value(table: str, column: str, value: Any) -> Any:
        """Checked like the database would store it; JSON goes through text, as in MySQL."""
        value = checked(value)
        if column in JSON_COLUMNS.get(table, ()) and value is not None:
            return json.loads(json.dumps(value))
        return value


class DbStore:
    """MySQL, as the engine's own user. Column names come from this code only, never from data."""

    def __init__(self, connection: Connection, connect: Callable[[], Connection] | None = None) -> None:
        self.connection = connection
        self._connect = connect

    def reconnect(self) -> None:
        """After MySQL went away: a new connection. Whatever was not committed is gone."""
        if self._connect is None:
            raise RuntimeError("this store cannot reconnect")
        # The old connection is broken anyway.
        with contextlib.suppress(Exception):
            self.connection.close()
        self.connection = self._connect()

    def insert(self, table: str, row: dict[str, Any]) -> int:
        columns = list(row)
        sql = f"INSERT INTO {table} ({_names(columns)}) VALUES ({', '.join(['%s'] * len(columns))})"
        with self.connection.cursor() as cursor:
            cursor.execute(sql, [self._value(table, column, row[column]) for column in columns])
            return int(cursor.lastrowid)

    def insert_many(self, table: str, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        columns = list(rows[0])
        sql = f"INSERT INTO {table} ({_names(columns)}) VALUES ({', '.join(['%s'] * len(columns))})"
        with self.connection.cursor() as cursor:
            cursor.executemany(sql, [[self._value(table, column, row[column]) for column in columns] for row in rows])

    def update(self, table: str, row_id: int, changes: dict[str, Any]) -> None:
        columns = list(changes)
        sql = f"UPDATE {table} SET {', '.join(f'`{column}` = %s' for column in columns)} WHERE id = %s"
        with self.connection.cursor() as cursor:
            cursor.execute(sql, [*(self._value(table, column, changes[column]) for column in columns), row_id])

    def replace(self, table: str, row: dict[str, Any]) -> None:
        columns = list(row)
        sql = f"REPLACE INTO {table} ({_names(columns)}) VALUES ({', '.join(['%s'] * len(columns))})"
        with self.connection.cursor() as cursor:
            cursor.execute(sql, [self._value(table, column, row[column]) for column in columns])

    def delete_account(self, account: str) -> None:
        _guard_live(account)
        with self.connection.cursor() as cursor:
            for table in ACCOUNT_TABLES:
                cursor.execute(f"DELETE FROM {table} WHERE account = %s", [account])

    def insert_new(self, table: str, rows: list[dict[str, Any]], key: tuple[str, ...]) -> None:
        """INSERT … ON DUPLICATE KEY: a row whose unique key is stored already stays as it is."""
        if not rows:
            return
        columns = list(rows[0])
        sql = (
            f"INSERT INTO {table} ({_names(columns)}) VALUES ({', '.join(['%s'] * len(columns))}) "
            "ON DUPLICATE KEY UPDATE id = id"
        )
        with self.connection.cursor() as cursor:
            cursor.executemany(sql, [[self._value(table, column, row[column]) for column in columns] for row in rows])

    def rows(
        self, table: str, *, order: str = "id", descending: bool = False, limit: int | None = None, **match: Any
    ) -> list[dict[str, Any]]:
        where = " AND ".join(
            f"`{column}` IS NULL" if value is None else f"`{column}` = %s" for column, value in match.items()
        )
        sql = f"SELECT * FROM {table}" + (f" WHERE {where}" if where else "") + f" ORDER BY `{order}`"
        sql += " DESC" if descending else ""
        sql += f" LIMIT {int(limit)}" if limit is not None else ""
        values = [self._value(table, column, value) for column, value in match.items() if value is not None]
        with self.connection.cursor() as cursor:
            cursor.execute(sql, values)
            return [
                {column: self._read(table, column, value) for column, value in row.items()} for row in cursor.fetchall()
            ]

    def commit(self) -> None:
        self.connection.commit()

    def rollback(self) -> None:
        self.connection.rollback()

    def lock(self, name: str) -> bool:
        """MySQL GET_LOCK: held by this connection; MySQL releases it when the process or connection dies.
        Lock names are server-wide: the database name is part of it, so the test database has its own."""
        with self.connection.cursor() as cursor:
            cursor.execute("SELECT GET_LOCK(CONCAT(DATABASE(), ':', %s), 0) AS taken", [name])
            row = cursor.fetchone()
        return row is not None and row["taken"] == 1

    @staticmethod
    def _value(table: str, column: str, value: Any) -> Any:
        value = checked(value)
        if column in JSON_COLUMNS.get(table, ()) and value is not None:
            return json.dumps(value)
        if isinstance(value, datetime):
            return value.replace(tzinfo=None)
        return value

    @staticmethod
    def _read(table: str, column: str, value: Any) -> Any:
        """As the engine wrote it: times in UTC, JSON as dicts."""
        if isinstance(value, datetime):
            return value.replace(tzinfo=UTC)
        if isinstance(value, Decimal):
            return _trimmed(value)
        if column in JSON_COLUMNS.get(table, ()) and isinstance(value, str):
            return json.loads(value)
        return value


def _trimmed(value: Decimal) -> Decimal:
    """DECIMAL(36,18) without its trailing zeros, the same number: texts say 2.99 HYPE, not 2.990000000000000000."""
    if value == value.to_integral_value():
        return value.quantize(Decimal(1))
    return value.normalize()

"""Where the engine writes: MySQL in production, memory in tests. The same rows either way.

Rows are plain dicts with column names from docs/contract.md. Callers decide when to commit.
"""

import json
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
JSON_COLUMNS = {"params", "rules", "source", "details", "data"}
MAX_DECIMALS = 18


class Store(Protocol):
    def insert(self, table: str, row: dict[str, Any]) -> int: ...

    def insert_many(self, table: str, rows: list[dict[str, Any]]) -> None: ...

    def update(self, table: str, row_id: int, changes: dict[str, Any]) -> None: ...

    def replace(self, table: str, row: dict[str, Any]) -> None:
        """Insert or overwrite the row with the same primary key (engine_state: the account)."""
        ...

    def delete_account(self, account: str) -> None: ...

    def commit(self) -> None: ...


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

    def insert(self, table: str, row: dict[str, Any]) -> int:
        rows = self.tables.setdefault(table, [])
        new = {key: self._value(key, value) for key, value in row.items()}
        new["id"] = max((old["id"] for old in rows), default=0) + 1
        rows.append(new)
        return int(new["id"])

    def insert_many(self, table: str, rows: list[dict[str, Any]]) -> None:
        for row in rows:
            self.insert(table, row)

    def update(self, table: str, row_id: int, changes: dict[str, Any]) -> None:
        row = next(row for row in self.tables[table] if row["id"] == row_id)
        row.update({key: self._value(key, value) for key, value in changes.items()})

    def replace(self, table: str, row: dict[str, Any]) -> None:
        self.tables[table] = [old for old in self.tables.get(table, []) if old["account"] != row["account"]]
        self.tables[table].append({key: self._value(key, value) for key, value in row.items()})

    def delete_account(self, account: str) -> None:
        _guard_live(account)
        for table in ACCOUNT_TABLES:
            self.tables[table] = [row for row in self.tables.get(table, []) if row.get("account") != account]

    def commit(self) -> None:
        self.commits += 1

    def rows(self, table: str, **match: Any) -> list[dict[str, Any]]:
        return [row for row in self.tables.get(table, []) if all(row.get(k) == v for k, v in match.items())]

    @staticmethod
    def _value(column: str, value: Any) -> Any:
        """Checked like the database would store it; JSON goes through text, as in MySQL."""
        value = checked(value)
        if column in JSON_COLUMNS and value is not None:
            return json.loads(json.dumps(value))
        return value


class DbStore:
    """MySQL, as the engine's own user. Column names come from this code only, never from data."""

    def __init__(self, connection: Connection) -> None:
        self.connection = connection

    def insert(self, table: str, row: dict[str, Any]) -> int:
        columns = list(row)
        sql = f"INSERT INTO {table} ({_names(columns)}) VALUES ({', '.join(['%s'] * len(columns))})"
        with self.connection.cursor() as cursor:
            cursor.execute(sql, [self._value(column, row[column]) for column in columns])
            return int(cursor.lastrowid)

    def insert_many(self, table: str, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        columns = list(rows[0])
        sql = f"INSERT INTO {table} ({_names(columns)}) VALUES ({', '.join(['%s'] * len(columns))})"
        with self.connection.cursor() as cursor:
            cursor.executemany(sql, [[self._value(column, row[column]) for column in columns] for row in rows])

    def update(self, table: str, row_id: int, changes: dict[str, Any]) -> None:
        columns = list(changes)
        sql = f"UPDATE {table} SET {', '.join(f'`{column}` = %s' for column in columns)} WHERE id = %s"
        with self.connection.cursor() as cursor:
            cursor.execute(sql, [*(self._value(column, changes[column]) for column in columns), row_id])

    def replace(self, table: str, row: dict[str, Any]) -> None:
        columns = list(row)
        sql = f"REPLACE INTO {table} ({_names(columns)}) VALUES ({', '.join(['%s'] * len(columns))})"
        with self.connection.cursor() as cursor:
            cursor.execute(sql, [self._value(column, row[column]) for column in columns])

    def delete_account(self, account: str) -> None:
        _guard_live(account)
        with self.connection.cursor() as cursor:
            for table in ACCOUNT_TABLES:
                cursor.execute(f"DELETE FROM {table} WHERE account = %s", [account])

    def commit(self) -> None:
        self.connection.commit()

    @staticmethod
    def _value(column: str, value: Any) -> Any:
        value = checked(value)
        if column in JSON_COLUMNS and value is not None:
            return json.dumps(value)
        if isinstance(value, datetime):
            return value.replace(tzinfo=None)
        return value

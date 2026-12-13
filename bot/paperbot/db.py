"""MySQL connection as the engine's own user. The admin panel owns the schema; see docs/contract.md."""

import os

import pymysql
import pymysql.cursors

type Connection = pymysql.connections.Connection[pymysql.cursors.DictCursor]


def connect(database: str | None = None, user: str | None = None, password: str | None = None) -> Connection:
    """DECIMAL columns come back as Decimal. Every session runs in UTC; nothing commits by itself."""
    return pymysql.connect(
        host=os.environ["DB_HOST"],
        port=int(os.environ.get("DB_PORT", "3306")),
        user=user or os.environ["DB_USERNAME"],
        password=password or os.environ["DB_PASSWORD"],
        database=database or os.environ["DB_DATABASE"],
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=False,
        init_command="SET time_zone = '+00:00'",
    )

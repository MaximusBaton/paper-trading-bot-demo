"""The engine's MySQL user has only the rights listed in docs/contract.md."""

import pymysql
import pytest

from paperbot.db import Connection
from paperbot.params import StrategyParams

# MySQL error codes for "command denied".
DENIED = {1142, 1143}


def denied(connection: Connection, sql: str) -> bool:
    with connection.cursor() as cursor:
        try:
            cursor.execute(sql)
        except pymysql.err.OperationalError as error:
            connection.rollback()
            return error.args[0] in DENIED
        except pymysql.err.ProgrammingError as error:
            connection.rollback()
            return error.args[0] in DENIED
    connection.rollback()
    return False


def test_engine_database_user_cannot_change_settings_or_create_tables(engine_db: Connection) -> None:
    assert denied(engine_db, "UPDATE settings SET leverage = 20")
    assert denied(engine_db, "INSERT INTO settings (id) VALUES (2)")
    assert denied(engine_db, "CREATE TABLE engine_made (id INT)")
    assert denied(engine_db, "ALTER TABLE cycles ADD COLUMN extra INT")
    assert denied(engine_db, "DROP TABLE decisions")
    assert denied(engine_db, "INSERT INTO bot_commands (command, source, requested_by, requested_at) "
                             "VALUES ('resume', 'admin', 'engine', NOW())")  # fmt: skip
    assert denied(engine_db, "UPDATE bot_commands SET command = 'resume'")
    assert denied(engine_db, "UPDATE events SET notified_at = NOW()")
    assert denied(engine_db, "SELECT * FROM users")


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM settings",
        "SELECT * FROM accounts",
        "UPDATE bot_commands SET status = status",
        "INSERT INTO decisions (account, decided_at, action, reason) VALUES ('replay', NOW(3), 'test', 'test')",
    ],
)
def test_engine_database_user_can_read_settings_and_write_its_own_tables(engine_db: Connection, sql: str) -> None:
    assert not denied(engine_db, sql)


def test_the_default_settings_in_the_database_match_the_strategy(engine_db: Connection) -> None:
    with engine_db.cursor() as cursor:
        cursor.execute("SELECT * FROM settings WHERE id = 1")
        row = cursor.fetchone()
    assert row is not None
    assert StrategyParams.from_row(row) == StrategyParams()

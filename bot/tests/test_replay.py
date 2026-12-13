"""Replay: the candle rules, determinism, its own account, and the invented stress crash."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from paperbot import replay, stress
from paperbot.dataset import Dataset
from paperbot.db import Connection
from paperbot.exchange import Candle, FundingRate
from paperbot.grid import full_grid_loss, level_price
from paperbot.params import StrategyParams
from paperbot.store import DbStore, MemoryStore
from paperbot.trader import Trader
from tests.common import HYPE

T0 = datetime(2026, 12, 1, tzinfo=UTC)
STEP = timedelta(minutes=15)
PARAMS = StrategyParams()
STOP = replace(PARAMS, stop_loss=Decimal("0.4"))
BIG = replace(PARAMS, deposit_fraction=Decimal("0.2"), max_grid_to_capital=Decimal("2"))
FLAT = ("100", "100", "100", "100")
# Grid from the Replay entry price 100.05 (100 plus 0.05% slippage).
LEVEL_1 = level_price(Decimal("100.05"), 1, PARAMS, HYPE)
LAST_LEVEL = level_price(Decimal("100.05"), 11, PARAMS, HYPE)


def d(value: str | int) -> Decimal:
    return Decimal(value)


def opened(index: int) -> datetime:
    return T0 + STEP * index


def closed(index: int) -> datetime:
    return T0 + STEP * (index + 1) - timedelta(milliseconds=1)


def dataset(rows: list[tuple[str, str, str, str]], funding: list[FundingRate] | None = None) -> Dataset:
    """Candles from (open, high, low, close), 15 minutes each from T0."""
    candles = [Candle(opened(i), closed(i), d(o), d(h), d(low), d(c), d(1)) for i, (o, h, low, c) in enumerate(rows)]
    return Dataset("HYPE", "15m", T0, 2, 10, candles, funding or [])


def run(
    rows: list[tuple[str, str, str, str]],
    params: StrategyParams = PARAMS,
    funding: list[FundingRate] | None = None,
    capital: str = "10000",
) -> tuple[MemoryStore, Trader]:
    store = MemoryStore()
    trader = replay.run(dataset(rows, funding), "replay", params, d(capital), store)
    return store, trader


def fills(store: MemoryStore) -> list[tuple[Any, Any, Any]]:
    return [(row["level"], row["price"], row["filled_at"]) for row in store.rows("fills")]


def test_grid_prices_used_below() -> None:
    levels = {"first": LEVEL_1, "last": LAST_LEVEL}
    assert levels == {"first": d("99.294"), "last": d("65.032")}


def test_49_57_entry_is_at_the_candle_open_plus_slippage_at_the_candle_open_time() -> None:
    store, _ = run([FLAT])
    (entry,) = store.rows("fills")
    assert (entry["price"], entry["size"], entry["notional"]) == (d("100.05"), d("1.84"), d("184.092"))
    assert (entry["liquidity"], entry["fee"]) == ("taker", d("184.092") * d("0.00045"))
    assert entry["filled_at"] == opened(0)
    assert store.rows("cycles")[0]["started_at"] == opened(0)


def test_48_50_grid_levels_fill_in_the_entry_candle_but_take_profit_does_not() -> None:
    store, _ = run([("100", "110", "99", "105"), ("105", "106", "104", "105")])
    assert fills(store)[:2] == [(0, d("100.05"), opened(0)), (1, LEVEL_1, closed(0))]
    sale = store.rows("fills", side="sell")
    assert [row["filled_at"] for row in sale] == [closed(1)]


def test_51_take_profit_does_not_count_in_a_candle_with_an_averaging_fill() -> None:
    store, _ = run([FLAT, ("100", "110", "99", "105"), ("105", "106", "104", "105")])
    assert fills(store)[1] == (1, LEVEL_1, closed(1))
    (sale,) = store.rows("fills", side="sell")
    assert sale["filled_at"] == closed(2)


def test_52_take_profit_fills_at_its_level_when_the_high_minus_slippage_reaches_it() -> None:
    # Take-profit = 100.05 × 1.006 = 100.6503. 100.70 × 0.9995 = 100.64965 is short of it, 100.71 is not.
    store, _ = run([FLAT, ("100", "100.70", "100", "100.5"), ("100.5", "100.71", "100", "100.5")])
    (sale,) = store.rows("fills", side="sell")
    assert (sale["price"], sale["size"], sale["filled_at"]) == (d("100.6503"), d("1.84"), closed(2))
    assert sale["fee"] == d("100.6503") * d("1.84") * d("0.00045")
    (cycle,) = store.rows("cycles")
    assert (cycle["close_reason"], cycle["ended_at"]) == ("take_profit", closed(2))


def test_t20_53_stop_fills_at_the_stop_price_minus_slippage() -> None:
    # Stop = 100.05 × (1 − 0.4) = 60.03; sold at 60.03 × 0.9995.
    store, _ = run([FLAT, ("100", "100", "60", "61")], params=STOP)
    (sale,) = store.rows("fills", side="sell")
    assert (sale["price"], sale["filled_at"]) == (d("59.999985"), closed(1))
    assert store.rows("cycles")[0]["close_reason"] == "stop_loss"


def test_t20_53_stop_fills_at_the_open_minus_slippage_if_the_candle_opened_below_it() -> None:
    store, _ = run([FLAT, ("100", "100", "70", "70"), ("55", "56", "54", "55")], params=STOP)
    (sale,) = store.rows("fills", side="sell")
    assert sale["price"] == d("54.9725")
    source = sale["source"]
    assert source["rule"] == "the stop-loss reached: sold at the open minus slippage"
    assert source["trigger_price"] == "60.03000000"


def test_54_c_stop_and_take_profit_in_one_candle_the_stop_counts_after_the_passed_levels_fill() -> None:
    store, trader = run([FLAT, ("100", "110", "60", "105")], params=STOP)
    rows = store.rows("fills")
    assert [row["level"] for row in rows] == [*range(12), None]
    assert all(row["filled_at"] == closed(1) for row in rows[1:])
    assert store.rows("cycles")[0]["close_reason"] == "stop_loss"
    assert trader.cycle is None
    assert trader.hold == ("stop_loss", "cycle 1 was closed by stop-loss")


def test_a_liquidation_in_replay_closes_records_the_loss_and_waits_for_a_person() -> None:
    store, trader = run([FLAT, ("100", "100", "64", "64"), ("64", "64", "30", "35"), FLAT, FLAT], params=BIG)
    (cycle,) = store.rows("cycles")
    assert cycle["close_reason"] == "liquidation"
    sale = store.rows("fills", side="sell")[0]
    trigger = d(sale["source"]["trigger_price"])
    assert d("40") < trigger < d("41")
    assert sale["price"] == (trigger * d("0.9995")).quantize(d("0.00000001"), rounding="ROUND_FLOOR")
    assert cycle["result"] < d("-9000")
    assert trader.cash == d("10000") + cycle["result"]
    assert trader.cycle is None
    waiting = store.rows("decisions", action="cycle_not_started")
    assert [row["reason"] for row in waiting] == [
        "cycle not started: waiting for a person to allow a new cycle (cycle 1 was closed by liquidation). "
        "Replay takes no commands, so it holds the open position until the data ends"
    ]
    (state,) = store.rows("engine_state")
    assert (state["hold_reason"], state["status"]) == ("liquidation", "stopped")


def test_h_a_cycle_still_open_at_the_end_stays_open_and_counts_in_equity_and_totals() -> None:
    store, trader = run([FLAT, ("100", "100", "90", "90"), ("90", "90", "90", "90")])
    (cycle,) = store.rows("cycles")
    assert cycle["status"] == "open"
    assert cycle.get("ended_at") is None
    open_cycle = trader.cycle
    assert open_cycle is not None
    open_result = open_cycle.position.size * 90 - open_cycle.position.cost
    assert open_result < 0
    equity = d("10000") - open_cycle.fees + open_result
    assert trader.equity(d("90")) == equity
    assert store.rows("equity_points")[-1]["equity"] == equity
    assert store.rows("equity_points")[-1]["price"] == d("90")
    assert trader.total_fees == open_cycle.fees
    assert [row["status"] for row in store.rows("orders") if row["level"] in (5, 6)] == ["filled", "open"]


def test_43_b_replay_funding_uses_the_previous_candle_close_once_per_hour_on_the_position_held() -> None:
    rates = [FundingRate(T0 + timedelta(hours=h), d("0.0000125")) for h in (-1, 0, 1, 2)]
    rows = [FLAT] * 3 + [("100", "100", "99.5", "99.5")] + [("99.5", "100", "99.5", "99.8")] * 6
    store, trader = run(rows, funding=rates)
    payments = store.rows("funding_payments")
    assert [(p["funding_time"], p["price"], p["price_source"]) for p in payments] == [
        (T0, d("100"), "candle_open"),
        (T0 + timedelta(hours=1), d("99.5"), "candle_close"),
        (T0 + timedelta(hours=2), d("99.8"), "candle_close"),
    ]
    assert all(p["position_size"] == d("1.84") for p in payments)
    assert payments[1]["amount"] == -(d("1.84") * d("99.5") * d("0.0000125"))
    assert trader.total_funding == sum(p["amount"] for p in payments)
    assert len(store.rows("ledger_entries", kind="funding")) == 3


def test_b_no_funding_without_a_position() -> None:
    rates = [FundingRate(T0 + timedelta(hours=h), d("0.0000125")) for h in (0, 1)]
    store, trader = run([FLAT] * 8, funding=rates, capital="100")
    assert trader.cycle is None
    assert store.rows("funding_payments") == []


def test_47_every_replay_fill_saves_its_candle_and_rule() -> None:
    store, _ = run([FLAT, ("100", "110", "99", "105"), ("105", "106", "104", "105")])
    for row in store.rows("fills"):
        assert row["trigger"] == "replay_candle"
        source = row["source"]
        assert set(source["candle"]) == {"open_time", "open", "high", "low", "close"}
        assert source["rule"]
    entry, grid, sale = (row["source"] for row in store.rows("fills"))
    assert entry["slippage"] == sale["slippage"] == "0.0005"
    assert "slippage" not in grid


def test_55_two_runs_give_identical_rows() -> None:
    first, second = MemoryStore(), MemoryStore()
    replay.run(stress.make(), "stress", PARAMS, d("10000"), first)
    replay.run(stress.make(), "stress", PARAMS, d("10000"), second)
    assert first.tables == second.tables
    assert len(first.rows("fills")) > 12


def test_56_a_rerun_clears_only_its_own_account_and_the_live_account_is_untouched() -> None:
    store = MemoryStore()
    store.insert("cycles", {"account": "live", "number": 1, "status": "open"})
    replay.run(stress.make(), "stress", PARAMS, d("10000"), store)
    stress_rows = {table: store.rows(table, account="stress") for table in store.tables}
    replay.run(dataset([FLAT, FLAT]), "replay", PARAMS, d("10000"), store)
    replay.run(dataset([FLAT, ("100", "110", "99", "105")]), "replay", PARAMS, d("10000"), store)
    assert store.rows("cycles", account="live") == [{"account": "live", "number": 1, "status": "open", "id": 1}]
    assert {table: store.rows(table, account="stress") for table in store.tables} == stress_rows
    assert len(store.rows("candles", account="replay")) == 2
    for table, rows in store.tables.items():
        ids = [row["id"] for row in rows if "id" in row]
        assert len(ids) == len(set(ids)), table
    assert [row["level"] for row in store.rows("fills", account="replay")] == [0, 1]
    with pytest.raises(ValueError, match="not on live"):
        replay.run(dataset([FLAT]), "live", PARAMS, d("10000"), store)
    with pytest.raises(ValueError, match="never deleted"):
        store.delete_account("live")


def test_57_record_times_come_from_the_candles_not_the_clock() -> None:
    data = stress.make()
    store = MemoryStore()
    replay.run(data, "stress", PARAMS, d("10000"), store)
    candle_times = {c.open_time for c in data.candles} | {c.close_time for c in data.candles}
    funding_times = {rate.time for rate in data.funding}
    columns = {
        "fills": "filled_at",
        "decisions": "decided_at",
        "events": "occurred_at",
        "equity_points": "at",
        "orders": "placed_at",
    }
    for table, column in columns.items():
        assert {row[column] for row in store.rows(table)} <= candle_times, table
    assert {row["occurred_at"] for row in store.rows("ledger_entries")} <= candle_times | funding_times
    assert {row["funding_time"] for row in store.rows("funding_payments")} <= funding_times


def test_58_replay_ignores_commands_and_writes_mysql_rows_exactly_as_in_memory(
    engine_db: Connection, admin_db: Connection
) -> None:
    with admin_db.cursor() as cursor:
        cursor.execute(
            "INSERT INTO bot_commands (command, source, requested_by, requested_at) "
            "VALUES ('emergency_stop', 'admin', 'test', NOW(3))"
        )
        command_id = cursor.lastrowid
    admin_db.commit()
    rows = [FLAT, ("100", "110", "99", "105"), ("105", "106", "104", "105"), ("105", "105", "90", "90")]
    rates = [FundingRate(T0, d("0.0000125"))]
    try:
        replay.run(dataset(rows, rates), "replay", PARAMS, d("10000"), DbStore(engine_db))
        memory, _ = run(rows, funding=rates)
        with engine_db.cursor() as cursor:
            cursor.execute("SELECT status, handled_at FROM bot_commands WHERE id = %s", [command_id])
            assert cursor.fetchone() == {"status": "requested", "handled_at": None}
            cursor.execute(
                "SELECT level, price, size, notional, fee, filled_at FROM fills WHERE account = 'replay' ORDER BY id"
            )
            saved = cursor.fetchall()
        expected = [
            (
                row["level"],
                row["price"],
                row["size"],
                row["notional"],
                row["fee"],
                row["filled_at"].replace(tzinfo=None),
            )
            for row in memory.rows("fills")
        ]
        assert [tuple(row.values()) for row in saved] == expected
        # Entry, a grid fill, take-profit, then a second cycle that averages down to 90.
        assert len(expected) == 10
    finally:
        with engine_db.cursor() as cursor:
            for table in ("equity_points", "events", "decisions", "ledger_entries", "funding_payments", "fills"):
                cursor.execute(f"DELETE FROM {table} WHERE account = 'replay'")
            for table in ("orders", "cycles", "candles", "engine_state"):
                cursor.execute(f"DELETE FROM {table} WHERE account = 'replay'")
        engine_db.commit()
        with admin_db.cursor() as cursor:
            cursor.execute("DELETE FROM bot_commands WHERE id = %s", [command_id])
        admin_db.commit()


def test_59_stress_entry_at_100_05_full_grid_at_65_losses_at_65_50_40_match_the_risk_table() -> None:
    data = stress.make()
    store = MemoryStore()
    trader = replay.run(data, "stress", PARAMS, d("10000"), store)
    assert data.source == "invented for the stress test: not market data"
    entry = store.rows("fills", account="stress")[0]
    assert (entry["price"], entry["filled_at"]) == (d("100.05"), stress.START)
    # The fall only: on the way back up the same prices come again.
    by_close: dict[Decimal, Candle] = {}
    for candle in data.candles[: stress.FLAT_CANDLES + stress.FALL_CANDLES]:
        by_close.setdefault(candle.close, candle)
    last_fill = store.rows("fills", level=11)[0]
    assert last_fill["filled_at"] == by_close[d("65")].close_time
    equity = {row["at"]: row["equity"] for row in store.rows("equity_points")}
    fees_after_grid = sum(row["fee"] for row in store.rows("fills", side="buy"))
    found = {}
    for price, drop in ((d("65"), d("0.35")), (d("50"), d("0.5")), (d("40"), d("0.6"))):
        candle = by_close[price]
        funding = sum(p["amount"] for p in store.rows("funding_payments") if p["funding_time"] <= candle.close_time)
        size = sum(row["size"] for row in store.rows("fills", side="buy"))
        cost = sum(row["notional"] for row in store.rows("fills", side="buy"))
        # Equity at that close, to the last digit: start + open result − fees + funding.
        assert equity[candle.close_time] == d("10000") + size * price - cost - fees_after_grid + funding
        loss = (d("10000") - equity[candle.close_time]) / d("10000")
        found[price] = round(loss * 100)
        # The risk table (no fees, no funding, entry at 100) and the stress run differ by less than one percent.
        assert abs(
            loss - Decimal(full_grid_loss(PARAMS, drop).numerator) / full_grid_loss(PARAMS, drop).denominator
        ) < (d("0.01"))
    assert found == {d("65"): 15, d("50"): 35, d("40"): 48}
    drawdowns = [row["message"] for row in store.rows("events", type="drawdown")]
    assert [message.split(":")[0] for message in drawdowns] == [
        "Drawdown reached 10%",
        "Drawdown reached 20%",
        "Drawdown reached 30%",
    ]
    assert trader.hold is not None and trader.hold[0] == "drawdown"
    (cycle,) = store.rows("cycles")
    assert cycle["close_reason"] == "take_profit"
    assert len(store.rows("cycles")) == 1


def test_the_low_of_the_candle_that_closes_a_cycle_counts_for_its_largest_open_loss() -> None:
    # Take-profit closes in the second candle; its low 99.3 came first, with 1.84 HYPE bought at 100.05.
    store, trader = run([FLAT, ("100", "101", "99.3", "100.5")])
    (cycle,) = store.rows("cycles")
    assert cycle["close_reason"] == "take_profit"
    assert cycle["max_drawdown"] == d("184.092") - d("1.84") * d("99.3") == d("1.38")


def test_a_stop_counts_its_sale_price_not_the_lower_low_after_the_sale() -> None:
    store, _ = run([FLAT, ("100", "100", "70", "70"), ("55", "56", "54", "55")], params=STOP)
    (cycle,) = store.rows("cycles")
    sale = store.rows("fills", side="sell")[0]
    assert sale["price"] == d("54.9725")
    assert cycle["max_drawdown"] == cycle["position_cost"] - cycle["position_size"] * d("54.9725")


def test_a_drawdown_alert_fires_on_the_candle_in_which_the_cycle_closes() -> None:
    params = replace(PARAMS, drawdown_alert_1=d("0.01"), drawdown_alert_2=d("0.02"))
    store, trader = run([FLAT, ("100", "100", "90.1", "92"), ("92", "101", "86.8", "100")], params=params)
    (alert,) = store.rows("events", type="drawdown")
    (cycle,) = store.rows("cycles")
    assert alert["occurred_at"] == cycle["ended_at"] == closed(2)
    assert alert["message"].startswith("Drawdown reached 1%")
    assert d("0.01") <= trader.max_drawdown < d("0.02")


def test_the_low_is_compared_with_the_highest_equity_before_the_candle() -> None:
    # The second candle closes at a new high (10,000.7452…) but its low came first, against the start capital.
    store, trader = run([FLAT, ("100", "100.6", "99.3", "100.5")])
    # Equity at the low: 10,000 − fee 0.0828414 + 1.84 × 99.3 − 184.092 = 9,998.5371586.
    assert trader.max_drawdown == d("0.00014628414")
    (state,) = store.rows("engine_state")
    assert state["max_drawdown"] == d("0.00014628414")
    assert store.rows("equity_points")[-1]["equity"] > d("10000")

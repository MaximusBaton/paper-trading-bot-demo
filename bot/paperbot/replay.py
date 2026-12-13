"""Replay: the same strategy, limits and accounting on saved candles, in seconds.

The rules for a candle are in docs/contract.md ("Replay"): open, then low, then high — the worse order.
Replay takes no commands and sends no notifications; its rows live in their own account.
"""

from collections import deque
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from typing import Any

from paperbot.dataset import Dataset
from paperbot.decimals import floor_to
from paperbot.exchange import AssetInfo, Candle
from paperbot.freshness import Freshness
from paperbot.grid import target_usdc
from paperbot.hyperliquid import rules_for
from paperbot.journal import Decision
from paperbot.paper import (
    candle_went_through,
    replay_buy_price,
    replay_forced_sell_price,
    replay_take_profit_reached,
)
from paperbot.params import StrategyParams
from paperbot.store import Store
from paperbot.strategy import NOT_STARTED, STARTED, Market, check_new_cycle
from paperbot.trader import Fill, Trader

ACCOUNTS = ("replay", "stress")


def run(data: Dataset, account: str, params: StrategyParams, start_capital: Decimal, store: Store) -> Trader:
    """Clear the account, then trade every candle. Settings are the ones passed in, read once."""
    if account not in ACCOUNTS:
        raise ValueError(f"Replay runs only on {', '.join(ACCOUNTS)}, not on {account}")
    asset = AssetInfo(data.coin, True, data.size_decimals, data.max_leverage, None, None)
    trader = Trader(account, store, start_capital, rules_for(asset))
    store.delete_account(account)
    store.insert_many("candles", [_candle_row(account, data.interval, candle) for candle in data.candles])
    funding = deque(sorted(data.funding, key=lambda rate: rate.time))
    previous_close: Decimal | None = None
    for candle in data.candles:
        started = trader.cycle is None and _start(trader, candle, params, asset)
        while funding and funding[0].time <= candle.close_time:
            rate = funding.popleft()
            if rate.time < candle.open_time:
                continue
            if previous_close is None:
                trader.pay_funding(rate.time, rate.rate, candle.open, "candle_open")
            else:
                trader.pay_funding(rate.time, rate.rate, previous_close, "candle_close")
        if trader.cycle is not None:
            filled = _fill_grid(trader, candle)
            forced = _forced_sale(trader, candle)
            # The lowest price the position was held at: the low, or the price a stop or liquidation sold at.
            trader.observe(candle.close_time, forced[2] if forced else candle.low)
            if forced:
                _forced_close(trader, candle, *forced)
            elif not started and not filled:
                _take_profit(trader, candle)
        trader.mark(candle.close_time, candle.close)
        previous_close = candle.close
    _save_state(trader, data.candles[-1].close_time if data.candles else None)
    store.commit()
    return trader


def _start(trader: Trader, candle: Candle, params: StrategyParams, asset: AssetInfo) -> bool:
    at = candle.open_time
    if trader.hold is not None:
        trader.refuse_once(
            at,
            Decision(
                NOT_STARTED,
                f"cycle not started: waiting for a person to allow a new cycle ({trader.hold[1]}). "
                "Replay takes no commands, so it holds the open position until the data ends",
                {"problem": "waiting_for_person"},
            ),
        )
        return False
    price = replay_buy_price(candle.open, params.replay_slippage)
    market = Market(asset.coin, asset, trader.rules, price, Freshness(()))
    decision = check_new_cycle(market, params, trader.cash)
    if decision.action != STARTED:
        trader.refuse_once(at, decision)
        return False
    budget = target_usdc(params.grid_size(trader.cash), params)[0]
    size = floor_to(budget / Fraction(price), trader.rules.size_decimals)
    source = _source(candle, "order 0 at the open plus slippage", params.replay_slippage)
    trader.start_cycle(at, params, Fill(price, size, price * size, "replay_candle", source), decision)
    return True


def _fill_grid(trader: Trader, candle: Candle) -> bool:
    cycle = trader.cycle
    assert cycle is not None
    filled = False
    for order in cycle.open_orders:
        if candle_went_through(order.price, candle):
            source = _source(candle, "the low went below the order price")
            fill = Fill(order.price, order.size, order.price * order.size, "replay_candle", source)
            trader.fill_grid_order(
                candle.close_time, order, fill, f"the candle low {candle.low} went below the order price"
            )
            filled = True
    return filled


def _forced_sale(trader: Trader, candle: Candle) -> tuple[Decimal, str, Decimal] | None:
    """Stop-loss or liquidation, whichever price the fall reached first: (trigger, purpose, sale price)."""
    cycle = trader.cycle
    assert cycle is not None
    triggers = [
        (price, purpose)
        for price, purpose in ((cycle.stop_price, "stop_loss"), (trader.liquidation_price(), "liquidation"))
        if price is not None and candle.low <= price
    ]
    if not triggers:
        return None
    trigger, purpose = max(triggers)
    return trigger, purpose, replay_forced_sell_price(trigger, candle.open, cycle.params.replay_slippage)


def _forced_close(trader: Trader, candle: Candle, trigger: Decimal, purpose: str, price: Decimal) -> None:
    """Grid orders above have filled; sell the whole position."""
    cycle = trader.cycle
    assert cycle is not None
    slippage = cycle.params.replay_slippage
    size = cycle.position.size
    words = "the stop-loss" if purpose == "stop_loss" else "the liquidation price"
    rule = "the open" if candle.open < trigger else words
    source = _source(candle, f"{words} reached: sold at {rule} minus slippage", slippage)
    source["trigger_price"] = str(trigger)
    trader.close(
        candle.close_time,
        purpose,
        Fill(price, size, price * size, "replay_candle", source),
        f"{purpose.replace('_', '-')}: the candle low {candle.low} reached {words} {trigger}; "
        f"{size} HYPE sold at {price} ({rule} minus {_percent(slippage)} slippage)",
    )


def _take_profit(trader: Trader, candle: Candle) -> None:
    cycle = trader.cycle
    assert cycle is not None
    slippage = cycle.params.replay_slippage
    take_profit = cycle.take_profit_price
    if not replay_take_profit_reached(candle.high, slippage, take_profit):
        return
    size = cycle.position.size
    source = _source(candle, "the high minus slippage reached take-profit", slippage)
    trader.close(
        candle.close_time,
        "take_profit",
        Fill(take_profit, size, take_profit * size, "replay_candle", source),
        f"take-profit: the candle high {candle.high} minus {_percent(slippage)} slippage reached {take_profit}; "
        f"{size} HYPE sold at the take-profit price",
    )


def _source(candle: Candle, rule: str, slippage: Decimal | None = None) -> dict[str, Any]:
    source: dict[str, Any] = {
        "type": "replay_candle",
        "rule": rule,
        "candle": {
            "open_time": candle.open_time.isoformat(),
            "open": str(candle.open),
            "high": str(candle.high),
            "low": str(candle.low),
            "close": str(candle.close),
        },
    }
    if slippage is not None:
        source["slippage"] = str(slippage)
    return source


def _percent(value: Decimal) -> str:
    return f"{(value * 100).normalize():f}%"


def _candle_row(account: str, interval: str, candle: Candle) -> dict[str, Any]:
    return {
        "account": account,
        "interval": interval,
        "open_time": candle.open_time,
        "close_time": candle.close_time,
        "open": candle.open,
        "high": candle.high,
        "low": candle.low,
        "close": candle.close,
        "volume": candle.volume,
    }


def _save_state(trader: Trader, at: datetime | None) -> None:
    if at is None:
        return
    trader.store.replace(
        "engine_state",
        {
            "account": trader.account,
            "status": "stopped",
            "hold_reason": trader.hold[0] if trader.hold else None,
            "hold_message": trader.hold[1] if trader.hold else None,
            "equity_peak": trader.peak,
            "max_drawdown": trader.max_drawdown,
            "drawdown_alerted": trader.alerted or None,
            "updated_at": at,
        },
    )

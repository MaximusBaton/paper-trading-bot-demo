"""One account's paper trading: cycles, fills, funding, cash and drawdown.

Live mode and Replay call the same methods; they differ only in where prices come from.
Every change is written to the store together with its reason (docs/contract.md).
"""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from typing import Any

from paperbot.decimals import ceil_to, floor_to, rounded, usd
from paperbot.exchange import TradingRules
from paperbot.grid import GridLevel, build_grid
from paperbot.journal import Decision, Event
from paperbot.paper import STORED_DECIMALS, average_price
from paperbot.params import StrategyParams
from paperbot.position import Position
from paperbot.risk import liquidation_price
from paperbot.store import Store

# Stop-loss and liquidation prices are kept to 8 decimals, like the take-profit price.
LEVEL_DECIMALS = 8
# From this grid order on (counting from 1), every fill is a notification.
NOTIFY_FROM_ORDER = 6
# Funding hours already paid are remembered this long; older ones cannot come again.
FUNDING_MEMORY = timedelta(hours=72)
# Closed cycles kept for funding booked after their close.
RECENT_CYCLES = 2


@dataclass
class GridOrder:
    level: int
    price: Decimal
    size: Decimal
    order_id: int
    filled: bool = False
    # Cancelled by an emergency stop: it will not fill.
    cancelled: bool = False


@dataclass
class Cycle:
    id: int
    number: int
    params: StrategyParams
    capital_at_start: Decimal
    grid_size: Decimal
    started_at: datetime
    entry_price: Decimal
    orders: list[GridOrder]
    position: Position
    # (time, size) of every buy, to know the position at a funding time.
    buys: list[tuple[datetime, Decimal]] = field(default_factory=list)
    fees: Decimal = Decimal(0)
    funding: Decimal = Decimal(0)
    max_drawdown: Decimal = Decimal(0)
    exhausted_at: datetime | None = None
    ended_at: datetime | None = None
    result: Decimal | None = None

    @property
    def filled_levels(self) -> int:
        return 1 + sum(order.filled for order in self.orders)

    @property
    def open_orders(self) -> list[GridOrder]:
        return [order for order in self.orders if not order.filled and not order.cancelled]

    @property
    def take_profit_price(self) -> Decimal:
        return self.position.take_profit_price(self.params.take_profit)

    @property
    def stop_price(self) -> Decimal | None:
        if self.params.stop_loss is None:
            return None
        return floor_to(self.entry_price * (1 - self.params.stop_loss), LEVEL_DECIMALS)

    def size_at(self, moment: datetime) -> Decimal:
        return sum((size for time, size in self.buys if time <= moment), Decimal(0))


@dataclass(frozen=True)
class Fill:
    """What a fill cost or brought, and the data it was calculated from."""

    price: Decimal
    size: Decimal
    notional: Decimal
    trigger: str
    source: dict[str, Any]


class Trader:
    def __init__(self, account: str, store: Store, start_capital: Decimal, rules: TradingRules) -> None:
        self.account = account
        self.store = store
        self.rules = rules
        self.start_capital = start_capital
        self.cash = start_capital
        self.cycle: Cycle | None = None
        self.cycles_started = 0
        self.peak = start_capital
        self.alerted = Decimal(0)
        # Why no new cycle may start until a person allows it: (code, words).
        self.hold: tuple[str, str] | None = None
        self.last_refusal: str | None = None
        self.paid_funding: set[datetime] = set()
        # For the summary: (cycle number, result, duration) of every closed cycle, and totals.
        self.closed: list[tuple[int, Decimal, timedelta]] = []
        # The live engine runs for months and needs no summary: it switches the list off.
        self.keeps_summary = True
        self.total_fees = Decimal(0)
        self.total_funding = Decimal(0)
        self.worst_drawdown = Fraction(0)
        # The settings of the last cycle, for drawdown alerts while no cycle is open.
        self.last_params: StrategyParams | None = None
        # Drawdown alerts count from here: the highest equity, or equity when a person lifted the 30% block.
        self.alert_peak = start_capital
        # A person paused the bot: the current cycle runs to its end, no new one starts.
        self.paused = False
        # A sale that must happen but has not yet: (stop_loss | liquidation | emergency_stop, trigger price).
        self.closing: tuple[str, Decimal | None] | None = None
        # Cycles closed lately, newest first: funding of an hour they were open in may be booked after the close.
        self.recent_closed: list[Cycle] = []

    # Journal

    def decide(self, at: datetime, decision: Decision, cycle_id: int | None = None) -> None:
        self.store.insert(
            "decisions",
            {
                "account": self.account,
                "cycle_id": cycle_id,
                "decided_at": at,
                "action": decision.action,
                "reason": decision.reason,
                "details": decision.details or None,
            },
        )

    def refuse_once(self, at: datetime, decision: Decision) -> bool:
        """A refusal is written when it changes, not on every price update. True when it was written."""
        if decision.reason == self.last_refusal:
            return False
        self.decide(at, decision)
        self.last_refusal = decision.reason
        return True

    def notify(self, at: datetime, event: Event, cycle_id: int | None = None) -> None:
        self.store.insert(
            "events",
            {
                "account": self.account,
                "cycle_id": cycle_id,
                "type": event.type,
                "message": event.message,
                "data": event.details or None,
                "occurred_at": at,
            },
        )

    def _ledger(self, at: datetime, cycle_id: int, kind: str, reference: str, amount: Decimal) -> None:
        self.cash += amount
        self.store.insert(
            "ledger_entries",
            {
                "account": self.account,
                "cycle_id": cycle_id,
                "kind": kind,
                "reference": reference,
                "amount": amount,
                "balance_after": self.cash,
                "occurred_at": at,
            },
        )

    # Money

    def equity(self, price: Decimal) -> Decimal:
        if self.cycle is None:
            return self.cash
        return self.cash + self.cycle.position.size * price - self.cycle.position.cost

    def liquidation_price(self) -> Decimal | None:
        if self.cycle is None:
            return None
        price = liquidation_price(
            self.cash, self.cycle.position.size, self.cycle.position.cost, self.rules.maintenance_margin_rate
        )
        return None if price is None else ceil_to(price, LEVEL_DECIMALS)

    # Cycle

    def start_cycle(self, at: datetime, params: StrategyParams, entry: Fill, decision: Decision) -> Cycle:
        """Order 0 has filled: write the cycle, its fill and the limit orders built from its price."""
        number = self.cycles_started + 1
        grid_size = params.grid_size(self.cash)
        cycle_id = self.store.insert(
            "cycles",
            {
                "account": self.account,
                "number": number,
                "status": "open",
                "started_at": at,
                "capital_at_start": self.cash,
                "grid_size": grid_size,
                "params": params.as_json(),
                "rules": rules_json(self.rules),
            },
        )
        self.cycles_started = number
        self.last_refusal = None
        self.last_params = params
        self.decide(at, decision, cycle_id)
        order_id = self._order(cycle_id, 0, "buy", "market", "entry", None, entry.size, "filled", at, at)
        grid = build_grid(entry.price, grid_size, params, self.rules)[1:]
        orders = [
            GridOrder(
                level.level,
                level.price,
                level.size,
                self._order(cycle_id, level.level, "buy", "limit", "grid", level.price, level.size, "open", at),
            )
            for level in grid
            if level.size > 0
        ]
        self._skipped_levels(at, cycle_id, grid)
        cycle = Cycle(
            id=cycle_id,
            number=number,
            params=params,
            capital_at_start=self.cash,
            grid_size=grid_size,
            started_at=at,
            entry_price=entry.price,
            orders=orders,
            position=Position(),
        )
        self.cycle = cycle
        self._fill(at, order_id, 0, "buy", entry, "taker", params.taker_fee)
        self._save_cycle(entry_price=entry.price)
        self.notify(
            at,
            Event(
                "cycle_started",
                f"Cycle {number} started: first order {usd(entry.notional)} USDC at {rounded(entry.price, 4)}. "
                f"Take-profit at {rounded(cycle.take_profit_price, 4)}.",
            ),
            cycle_id,
        )
        return cycle

    def _skipped_levels(self, at: datetime, cycle_id: int, grid: list[GridLevel]) -> None:
        for level in grid:
            if level.size == 0:
                self.decide(
                    at,
                    Decision(
                        "grid_order_skipped",
                        f"grid order {level.level + 1} skipped: its share buys less than the smallest size step",
                    ),
                    cycle_id,
                )

    def fill_grid_order(self, at: datetime, order: GridOrder, fill: Fill, reason: str) -> None:
        cycle = self._open_cycle()
        order.filled = True
        self._fill(at, order.order_id, order.level, "buy", fill, "maker", cycle.params.maker_fee)
        self.store.update("orders", order.order_id, {"status": "filled", "closed_at": at})
        if not cycle.open_orders:
            cycle.exhausted_at = at
        self._save_cycle()
        total = cycle.params.order_count
        self.decide(
            at,
            Decision(
                "grid_order_filled",
                f"grid order {order.level + 1} of {total} filled at {order.price}: {reason}. "
                f"Average price {rounded(cycle.position.average_price, 4)}, "
                f"take-profit {rounded(cycle.take_profit_price, 4)}",
            ),
            cycle.id,
        )
        if order.level + 1 >= NOTIFY_FROM_ORDER:
            self.notify(
                at,
                Event(
                    "grid_order_filled",
                    f"Order {order.level + 1} of {total} filled at {order.price}. Average price "
                    f"{rounded(cycle.position.average_price, 4)}, take-profit {rounded(cycle.take_profit_price, 4)}.",
                ),
                cycle.id,
            )
        if cycle.exhausted_at == at:
            self.notify(
                at,
                Event(
                    "grid_exhausted",
                    f"All {cycle.filled_levels} orders of cycle {cycle.number} have filled; no orders below "
                    f"{order.price}. The bot holds the position and pays funding until the price returns to "
                    f"take-profit at {rounded(cycle.take_profit_price, 4)}.",
                ),
                cycle.id,
            )

    def pay_funding(
        self, time: datetime, rate: Decimal, price: Decimal, price_source: str, booked_at: datetime | None = None
    ) -> bool:
        """Once per hour, on the position held at that moment, by the cycle that held it, even if it has closed
        since (live: the rate is known only after the hour). False when nothing is due."""
        hour = time.replace(minute=0, second=0, microsecond=0)
        cycle = self.cycle_held_at(time)
        if cycle is None or hour in self.paid_funding:
            return False
        size = cycle.size_at(time)
        amount = -floor_to_zero(size * price * rate)
        payment_id = self.store.insert(
            "funding_payments",
            {
                "account": self.account,
                "cycle_id": cycle.id,
                "funding_time": time,
                "rate": rate,
                "price": price,
                "price_source": price_source,
                "position_size": size,
                "amount": amount,
            },
        )
        self.paid_funding = {paid for paid in self.paid_funding if paid > hour - FUNDING_MEMORY} | {hour}
        cycle.funding += amount
        self.total_funding += amount
        self._ledger(booked_at or time, cycle.id, "funding", f"funding:{payment_id}", amount)
        if cycle is self.cycle:
            self._save_cycle()
        else:
            # Closed already: its result changes by this payment.
            assert cycle.result is not None
            cycle.result += amount
            self.store.update("cycles", cycle.id, {"funding": cycle.funding, "result": cycle.result})
        return True

    def cycle_held_at(self, moment: datetime) -> Cycle | None:
        for cycle in (self.cycle, *self.recent_closed):
            if cycle is None or cycle.started_at > moment:
                continue
            if (cycle.ended_at is None or moment < cycle.ended_at) and cycle.size_at(moment) > 0:
                return cycle
        return None

    def close(self, at: datetime, purpose: str, fill: Fill, reason: str) -> None:
        """Sell the whole position: take-profit, stop-loss, liquidation or emergency stop."""
        cycle = self._open_cycle()
        order_id = self._order(cycle.id, None, "sell", "market", purpose, None, fill.size, "filled", at, at)
        fee = self._fill(at, order_id, None, "sell", fill, "taker", cycle.params.taker_fee)
        trade_result = fill.notional - cycle.position.cost
        self._ledger(at, cycle.id, "trade_result", f"cycle:{cycle.id}:result", trade_result)
        result = trade_result - cycle.fees + cycle.funding
        for order in cycle.open_orders:
            self.store.update("orders", order.order_id, {"status": "cancelled", "closed_at": at})
        self.store.update(
            "cycles",
            cycle.id,
            {
                "status": "closed",
                "close_reason": purpose,
                "ended_at": at,
                "result": result,
                "fees": cycle.fees,
                "liquidation_price": None,
            },
        )
        self.decide(at, Decision(purpose, reason, {"fee": str(fee), "result": str(result)}), cycle.id)
        if self.keeps_summary:
            self.closed.append((cycle.number, result, at - cycle.started_at))
        cycle.ended_at, cycle.result = at, result
        self.recent_closed = [cycle, *self.recent_closed][:RECENT_CYCLES]
        self.closing = None
        self.cycle = None
        sign = "+" if result >= 0 else "−"
        words = {"take_profit": "take-profit", "stop_loss": "stop-loss", "liquidation": "liquidation"}
        self.notify(
            at,
            Event(
                "cycle_closed",
                f"Cycle {cycle.number} closed by {words.get(purpose, purpose.replace('_', ' '))} at "
                f"{rounded(fill.price, 4)}: result {sign}{usd(abs(result))} USDC after fees and funding.",
                {"result": str(result)},
            ),
            cycle.id,
        )
        if purpose in ("stop_loss", "liquidation"):
            self.hold = (purpose, f"cycle {cycle.number} was closed by {words[purpose]}")

    # A person's commands (live)

    def pause(self, at: datetime) -> str:
        if self.paused:
            return "already paused: nothing changed"
        self.paused = True
        text = "paused: no new cycle starts until Resume"
        if self.cycle is not None:
            text += f"; cycle {self.cycle.number} runs on to its take-profit"
        self.decide(at, Decision("paused", text))
        return text

    def emergency_stop(self, at: datetime, who: str) -> str:
        """Cancel the grid at once, forbid new cycles, sell the position at market (T14)."""
        if self.hold is not None and self.hold[0] == "emergency_stop":
            return "already stopped: nothing changed"
        self.hold = ("emergency_stop", f"emergency stop by {who}")
        cycle = self.cycle
        if cycle is None:
            text = "emergency stop: no position was open; no new cycle starts until Resume"
        else:
            orders = cycle.open_orders
            for order in orders:
                order.cancelled = True
                self.store.update(
                    "orders",
                    order.order_id,
                    {"status": "cancelled", "status_reason": "emergency stop", "closed_at": at},
                )
            self.closing = ("emergency_stop", None)
            text = (
                f"emergency stop: {len(orders)} grid orders cancelled; {cycle.position.size} HYPE are being sold "
                "at market; no new cycle starts until Resume"
            )
        self.decide(at, Decision("emergency_stop", text, {"by": who}), cycle.id if cycle else None)
        self.notify(at, Event("emergency_stop", text[0].upper() + text[1:] + "."), cycle.id if cycle else None)
        return text

    def resume(self, at: datetime, price: Decimal | None) -> tuple[bool, str]:
        """A person allows new cycles again. Refused while an emergency stop is still selling."""
        if self.closing is not None and self.closing[0] == "emergency_stop":
            return False, "refused: the emergency stop is still selling the position; Resume after it is sold"
        if not self.paused and self.hold is None:
            return True, "nothing to resume: the bot was running"
        text = f"resumed after: {self.hold[1]}" if self.hold else "resumed after a pause"
        if self.hold is not None and self.hold[0] == "drawdown":
            self.alert_peak = self.equity(price) if price is not None else self.cash
            self.alerted = Decimal(0)
            text += f"; drawdown alerts now count from equity {usd(self.alert_peak)} USDC"
        self.hold, self.paused, self.last_refusal = None, False, None
        self.decide(at, Decision("resumed", text))
        return True, text

    # Equity and drawdown

    def observe(self, at: datetime, price: Decimal) -> None:
        """The open position was held while the price was at `price`: a candle low, a best bid, or the price a stop
        or liquidation sold at. Counts for the cycle's largest open loss, the account's largest drawdown and the
        drawdown alerts, against the highest equity before this moment. Call it before a close in the same candle."""
        cycle = self.cycle
        if cycle is None:
            return
        open_loss = cycle.position.cost - cycle.position.size * price
        if open_loss > cycle.max_drawdown:
            cycle.max_drawdown = open_loss
            self._save_cycle()
        self._drawdown(at, self.equity(price))

    def mark(self, at: datetime, close: Decimal) -> None:
        """An equity point at the close price (Replay: every candle; live: once a minute). Only after it may the
        highest equity rise."""
        equity = self.equity(close)
        self._drawdown(at, equity)
        self.peak = max(self.peak, equity)
        self.alert_peak = max(self.alert_peak, equity)
        if equity == self.alert_peak:
            self.alerted = Decimal(0)
        self.store.insert(
            "equity_points",
            {
                "account": self.account,
                "at": at,
                "price": close,
                "equity": equity,
                "drawdown": floor_to((Fraction(self.peak) - Fraction(equity)) / Fraction(self.peak), 18),
            },
        )

    @property
    def max_drawdown(self) -> Decimal:
        """The account's largest drawdown so far, as stored: truncated to 18 decimals."""
        return floor_to(self.worst_drawdown, 18)

    def _drawdown(self, at: datetime, equity: Decimal) -> None:
        self.worst_drawdown = max(self.worst_drawdown, Fraction(self.peak - equity) / Fraction(self.peak))
        # Alerts: from the highest equity, or from equity when a person lifted the 30% block (then higher since).
        worst = Fraction(self.alert_peak - equity) / Fraction(self.alert_peak)
        params = self.cycle.params if self.cycle else self.last_params
        if params is None:
            return
        for limit in (params.drawdown_alert_1, params.drawdown_alert_2, params.drawdown_block):
            if worst >= Fraction(limit) and limit > self.alerted:
                self.alerted = limit
                message = (
                    f"Drawdown reached {rounded(limit * 100, 0)}%: equity {usd(equity)} USDC, "
                    f"highest {usd(self.alert_peak)} USDC."
                )
                if limit == params.drawdown_block:
                    message += " No new cycle starts until a person allows it."
                    if self.cycle is not None:
                        message += " The open position stays: there is no stop."
                    self.hold = ("drawdown", f"drawdown reached {rounded(limit * 100, 0)}%")
                cycle_id = self.cycle.id if self.cycle else None
                self.notify(at, Event("drawdown", message, {"drawdown": str(rounded(worst, 6))}), cycle_id)

    # After a restart

    @classmethod
    def restore(cls, account: str, store: Store, start_capital: Decimal, rules: TradingRules) -> Trader:
        """The account as the database has it: cash, the open cycle with its orders, the state (T02)."""
        trader = cls(account, store, start_capital, rules)
        last = store.rows("ledger_entries", account=account, descending=True, limit=1)
        if last:
            trader.cash = last[0]["balance_after"]
        cycles = store.rows("cycles", account=account, order="number", descending=True, limit=1 + RECENT_CYCLES)
        if cycles:
            trader.cycles_started = int(cycles[0]["number"])
            trader.last_params = StrategyParams.from_row(cycles[0]["params"])
        for row in cycles:
            cycle = trader._load_cycle(row)
            if row["status"] == "open":
                trader.cycle = cycle
            else:
                trader.recent_closed.append(cycle)
        trader.recent_closed = trader.recent_closed[:RECENT_CYCLES]
        for payment in store.rows("funding_payments", account=account, descending=True, limit=72):
            trader.paid_funding.add(payment["funding_time"].replace(minute=0, second=0, microsecond=0))
        states = store.rows("engine_state", account=account, order="account")
        if states:
            state = states[0]
            trader.peak = state["equity_peak"] or start_capital
            trader.alert_peak = state["drawdown_base"] or trader.peak
            trader.alerted = state["drawdown_alerted"] or Decimal(0)
            trader.worst_drawdown = Fraction(state["max_drawdown"] or 0)
            if state["hold_reason"]:
                trader.hold = (state["hold_reason"], state["hold_message"] or state["hold_reason"])
            trader.paused = state["status"] == "paused"
            if state["closing_reason"]:
                trader.closing = (state["closing_reason"], state["closing_price"])
        return trader

    def _load_cycle(self, row: dict[str, Any]) -> Cycle:
        orders = self.store.rows("orders", cycle_id=row["id"])
        fills = self.store.rows("fills", cycle_id=row["id"])
        buys = [fill for fill in fills if fill["side"] == "buy"]
        return Cycle(
            id=row["id"],
            number=row["number"],
            params=StrategyParams.from_row(row["params"]),
            capital_at_start=row["capital_at_start"],
            grid_size=row["grid_size"],
            started_at=row["started_at"],
            entry_price=row["entry_price"],
            orders=[
                GridOrder(
                    order["level"],
                    order["price"],
                    order["size"],
                    order["id"],
                    filled=order["status"] == "filled",
                    cancelled=order["status"] == "cancelled",
                )
                for order in orders
                if order["type"] == "limit"
            ],
            position=Position(
                sum((fill["size"] for fill in buys), Decimal(0)), sum((fill["notional"] for fill in buys), Decimal(0))
            ),
            buys=[(fill["filled_at"], fill["size"]) for fill in buys],
            fees=sum((fill["fee"] for fill in fills), Decimal(0)),
            funding=row["funding"],
            max_drawdown=row["max_drawdown"],
            exhausted_at=row["grid_exhausted_at"],
            ended_at=row.get("ended_at"),
            result=row.get("result"),
        )

    def state(self) -> dict[str, Any]:
        """This account's part of the engine_state row."""
        return {
            "account": self.account,
            "status": "paused" if self.paused else "running",
            "hold_reason": self.hold[0] if self.hold else None,
            "hold_message": self.hold[1] if self.hold else None,
            "equity_peak": self.peak,
            "drawdown_base": self.alert_peak,
            "drawdown_alerted": self.alerted or None,
            "max_drawdown": self.max_drawdown,
            "close_pending": self.closing is not None,
            "closing_reason": self.closing[0] if self.closing else None,
            "closing_price": self.closing[1] if self.closing else None,
        }

    # Rows

    def _open_cycle(self) -> Cycle:
        if self.cycle is None:
            raise RuntimeError("no open cycle")
        return self.cycle

    def _order(
        self,
        cycle_id: int,
        level: int | None,
        side: str,
        order_type: str,
        purpose: str,
        price: Decimal | None,
        size: Decimal,
        status: str,
        placed_at: datetime,
        closed_at: datetime | None = None,
    ) -> int:
        return self.store.insert(
            "orders",
            {
                "account": self.account,
                "cycle_id": cycle_id,
                "level": level,
                "side": side,
                "type": order_type,
                "purpose": purpose,
                "price": price,
                "size": size,
                "status": status,
                "placed_at": placed_at,
                "closed_at": closed_at,
            },
        )

    def _fill(
        self,
        at: datetime,
        order_id: int,
        level: int | None,
        side: str,
        fill: Fill,
        liquidity: str,
        fee_rate: Decimal,
    ) -> Decimal:
        cycle = self._open_cycle()
        fee = fill.notional * fee_rate
        fill_id = self.store.insert(
            "fills",
            {
                "account": self.account,
                "cycle_id": cycle.id,
                "order_id": order_id,
                "level": level,
                "side": side,
                "liquidity": liquidity,
                "price": fill.price,
                "size": fill.size,
                "notional": fill.notional,
                "fee_rate": fee_rate,
                "fee": fee,
                "filled_at": at,
                "trigger": fill.trigger,
                "source": fill.source,
            },
        )
        cycle.fees += fee
        self.total_fees += fee
        self._ledger(at, cycle.id, "fee", f"fill:{fill_id}:fee", -fee)
        if side == "buy":
            cycle.position = Position(cycle.position.size + fill.size, cycle.position.cost + fill.notional)
            cycle.buys.append((at, fill.size))
        return fee

    def _save_cycle(self, **extra: Any) -> None:
        cycle = self._open_cycle()
        position = cycle.position
        self.store.update(
            "cycles",
            cycle.id,
            {
                **extra,
                "filled_levels": cycle.filled_levels,
                "position_size": position.size,
                "position_cost": position.cost,
                "average_price": average_price(position.cost, position.size),
                "take_profit_price": cycle.take_profit_price,
                "liquidation_price": self.liquidation_price(),
                "stop_price": cycle.stop_price,
                "fees": cycle.fees,
                "funding": cycle.funding,
                "max_drawdown": cycle.max_drawdown,
                "grid_exhausted_at": cycle.exhausted_at,
            },
        )


def rules_json(rules: TradingRules) -> dict[str, Any]:
    """The exchange's order rules a cycle was built with, numbers as text: paper:verify needs them."""
    return {key: value if isinstance(value, int) else str(value) for key, value in asdict(rules).items()}


def floor_to_zero(value: Decimal) -> Decimal:
    """Truncate toward zero to the stored 18 decimals."""
    magnitude = floor_to(abs(value), STORED_DECIMALS)
    return magnitude if value >= 0 else -magnitude

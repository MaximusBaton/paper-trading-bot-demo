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


@dataclass
class GridOrder:
    level: int
    price: Decimal
    size: Decimal
    order_id: int
    filled: bool = False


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

    @property
    def filled_levels(self) -> int:
        return 1 + sum(order.filled for order in self.orders)

    @property
    def open_orders(self) -> list[GridOrder]:
        return [order for order in self.orders if not order.filled]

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
        self.total_fees = Decimal(0)
        self.total_funding = Decimal(0)
        self.worst_drawdown = Fraction(0)
        # The settings of the last cycle, for drawdown alerts while no cycle is open.
        self.last_params: StrategyParams | None = None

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

    def refuse_once(self, at: datetime, decision: Decision) -> None:
        """A refusal is written when it changes, not on every price update."""
        if decision.reason != self.last_refusal:
            self.decide(at, decision)
            self.last_refusal = decision.reason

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

    def pay_funding(self, time: datetime, rate: Decimal, price: Decimal, price_source: str) -> bool:
        """Once per hour, on the position held at that moment. False when nothing is due."""
        cycle = self.cycle
        if cycle is None or time in self.paid_funding:
            return False
        size = cycle.size_at(time)
        if size == 0:
            return False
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
        self.paid_funding.add(time)
        cycle.funding += amount
        self.total_funding += amount
        self._ledger(time, cycle.id, "funding", f"funding:{payment_id}", amount)
        self._save_cycle()
        return True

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
        self.closed.append((cycle.number, result, at - cycle.started_at))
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
        if equity == self.peak:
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
        worst = Fraction(self.peak - equity) / Fraction(self.peak)
        self.worst_drawdown = max(self.worst_drawdown, worst)
        params = self.cycle.params if self.cycle else self.last_params
        if params is None:
            return
        for limit in (params.drawdown_alert_1, params.drawdown_alert_2, params.drawdown_block):
            if worst >= Fraction(limit) and limit > self.alerted:
                self.alerted = limit
                message = (
                    f"Drawdown reached {rounded(limit * 100, 0)}%: equity {usd(equity)} USDC, "
                    f"highest {usd(self.peak)} USDC."
                )
                if limit == params.drawdown_block:
                    message += " No new cycle starts until a person allows it."
                    if self.cycle is not None:
                        message += " The open position stays: there is no stop."
                    self.hold = ("drawdown", f"drawdown reached {rounded(limit * 100, 0)}%")
                cycle_id = self.cycle.id if self.cycle else None
                self.notify(at, Event("drawdown", message, {"drawdown": str(rounded(worst, 6))}), cycle_id)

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

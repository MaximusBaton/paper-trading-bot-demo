"""Strategy settings. The admin panel writes them to the settings table; a cycle keeps its own copy."""

from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any

from paperbot.decimals import dec, pct


@dataclass(frozen=True)
class StrategyParams:
    deposit_fraction: Decimal = Decimal("0.1")
    leverage: int = 10
    max_grid_to_capital: Decimal = Decimal("1")
    order_count: int = 12
    grid_overlap: Decimal = Decimal("0.35")
    martingale: Decimal = Decimal("0.25")
    density: Decimal = Decimal("1.6")
    take_profit: Decimal = Decimal("0.006")
    stop_loss: Decimal | None = None
    taker_fee: Decimal = Decimal("0.00045")
    maker_fee: Decimal = Decimal("0.00015")
    drawdown_alert_1: Decimal = Decimal("0.1")
    drawdown_alert_2: Decimal = Decimal("0.2")
    drawdown_block: Decimal = Decimal("0.3")
    replay_slippage: Decimal = Decimal("0.0005")

    def grid_size(self, capital: Decimal) -> Decimal:
        """The whole grid in USDC: the bot's deposit times the leverage."""
        return capital * self.deposit_fraction * self.leverage

    def problems(self) -> list[str]:
        """Settings the engine will not trade with, in words. Empty when all is fine."""
        found = []
        if self.order_count < 2:
            found.append(f"the grid needs at least 2 orders, it has {self.order_count}")
        if not Decimal(0) < self.grid_overlap < Decimal(1):
            found.append(f"grid overlap {pct(self.grid_overlap)} must be between 0% and 100%")
        if self.stop_loss is not None and self.stop_loss <= self.grid_overlap:
            found.append(
                f"stop-loss {pct(self.stop_loss)} below the first order must be further down than "
                f"the grid overlap of {pct(self.grid_overlap)}: otherwise it would close the "
                "position before the last grid order"
            )
        return found

    def as_json(self) -> dict[str, Any]:
        """Numbers as text, so no float ever appears in the stored copy."""
        return {key: None if value is None else str(value) for key, value in asdict(self).items()}

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> StrategyParams:
        """From a settings row or a stored copy."""
        stop_loss = row.get("stop_loss")
        return cls(
            deposit_fraction=dec(row["deposit_fraction"]),
            leverage=int(row["leverage"]),
            max_grid_to_capital=dec(row["max_grid_to_capital"]),
            order_count=int(row["order_count"]),
            grid_overlap=dec(row["grid_overlap"]),
            martingale=dec(row["martingale"]),
            density=dec(row["density"]),
            take_profit=dec(row["take_profit"]),
            stop_loss=None if stop_loss is None else dec(stop_loss),
            taker_fee=dec(row["taker_fee"]),
            maker_fee=dec(row["maker_fee"]),
            drawdown_alert_1=dec(row["drawdown_alert_1"]),
            drawdown_alert_2=dec(row["drawdown_alert_2"]),
            drawdown_block=dec(row["drawdown_block"]),
            replay_slippage=dec(row["replay_slippage"]),
        )

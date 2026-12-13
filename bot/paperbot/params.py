"""Strategy settings. The admin panel writes them to the settings table; a cycle keeps its own copy.

Allowed values are in LIMITS below and in docs/contract.md; the admin panel checks the same.
"""

from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any

from paperbot.decimals import dec, floor_to

# Field: (lowest, highest) allowed, both included. Fractions: 0.006 = 0.6%.
LIMITS: dict[str, tuple[Decimal, Decimal]] = {
    "deposit_fraction": (Decimal("0.001"), Decimal("1")),
    # Hyperliquid's highest maximum leverage is 40x; the exchange's limit for HYPE is checked separately.
    "leverage": (Decimal("1"), Decimal("40")),
    "max_grid_to_capital": (Decimal("0.1"), Decimal("10")),
    "order_count": (Decimal("2"), Decimal("50")),
    "grid_overlap": (Decimal("0.01"), Decimal("0.9")),
    "martingale": (Decimal("0"), Decimal("1")),
    "density": (Decimal("0.5"), Decimal("3")),
    "take_profit": (Decimal("0.001"), Decimal("0.1")),
    "stop_loss": (Decimal("0.01"), Decimal("0.95")),
    "taker_fee": (Decimal("0"), Decimal("0.01")),
    "maker_fee": (Decimal("0"), Decimal("0.01")),
    "drawdown_alert_1": (Decimal("0.01"), Decimal("0.99")),
    "drawdown_alert_2": (Decimal("0.01"), Decimal("0.99")),
    "drawdown_block": (Decimal("0.01"), Decimal("0.99")),
    "replay_slippage": (Decimal("0"), Decimal("0.01")),
}
# Fields shown as plain numbers, not as percentages.
PLAIN = {"leverage", "max_grid_to_capital", "order_count", "density"}
# Most decimals allowed. Density: the exact price check raises numbers to the power of its denominator,
# 2 decimals keep that fast. Fees and slippage: so every fee and Replay price stays exact in 18 decimals.
MAX_DECIMALS = {"density": 2, "taker_fee": 6, "maker_fee": 6, "replay_slippage": 6}
# Grid size is rounded down to this many decimals.
GRID_SIZE_DECIMALS = 8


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
        """The whole grid in USDC: the bot's deposit times the leverage, rounded down to 8 decimals."""
        return floor_to(capital * self.deposit_fraction * self.leverage, GRID_SIZE_DECIMALS)

    def problems(self) -> list[str]:
        """Settings the engine will not trade with, in words. Empty when all is fine."""
        found = []
        for name, (lowest, highest) in LIMITS.items():
            value = getattr(self, name)
            if value is None:
                continue
            if not lowest <= Decimal(value) <= highest:
                found.append(
                    f"{_label(name)} {_show(name, Decimal(value))} must be from {_show(name, lowest)} "
                    f"to {_show(name, highest)}"
                )
        for name, decimals in MAX_DECIMALS.items():
            value = getattr(self, name)
            if value.normalize().as_tuple().exponent < -decimals:
                found.append(f"{_label(name)} {_show(name, value)} may have at most {decimals} decimals")
        if self.stop_loss is not None and self.stop_loss <= self.grid_overlap:
            found.append(
                f"stop-loss {_show('stop_loss', self.stop_loss)} below the first order must be further down "
                f"than the grid overlap of {_show('grid_overlap', self.grid_overlap)}: otherwise it would close "
                "the position before the last grid order"
            )
        if not self.drawdown_alert_1 < self.drawdown_alert_2 < self.drawdown_block:
            found.append(
                f"drawdown limits must grow: first alert {_show('drawdown_alert_1', self.drawdown_alert_1)}, "
                f"second alert {_show('drawdown_alert_2', self.drawdown_alert_2)}, "
                f"no new cycles from {_show('drawdown_block', self.drawdown_block)}"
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


def _label(name: str) -> str:
    return name.replace("_", " ").replace("stop loss", "stop-loss")


def _show(name: str, value: Decimal) -> str:
    """0.006 -> 0.6%, exactly; plain numbers as they are."""
    if name in PLAIN:
        return f"{value.normalize():f}" + ("x" if name in ("leverage", "max_grid_to_capital") else "")
    return f"{(value * 100).normalize():f}%"

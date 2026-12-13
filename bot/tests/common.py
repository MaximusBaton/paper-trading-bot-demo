"""Values shared by the tests."""

from datetime import UTC, datetime
from decimal import Decimal

from paperbot.exchange import TradingRules

# Frozen time for tests that do not use saved exchange answers.
NOW = datetime(2026, 12, 13, 20, 5, tzinfo=UTC)

# HYPE on Hyperliquid, from the saved meta answer: 2 size decimals, max leverage 10x.
HYPE = TradingRules(
    size_decimals=2,
    price_significant_figures=5,
    price_max_decimals=4,
    min_order_value=Decimal("10"),
    maintenance_margin_rate=Decimal("0.05"),
)

"""Strategy decisions: pure code. In: market, settings, account. Out: a decision and its reason.

No database, no network and no clock here, so every decision can be replayed in a test.
"""

from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from paperbot.decimals import ceil_to, floor_to, rounded, usd
from paperbot.exchange import AssetInfo, TradingRules
from paperbot.freshness import Freshness
from paperbot.grid import build_grid, target_usdc
from paperbot.journal import Decision
from paperbot.params import StrategyParams
from paperbot.risk import liquidation_price

NOT_STARTED = "cycle_not_started"
STARTED = "start_cycle"


@dataclass(frozen=True)
class Market:
    coin: str
    asset: AssetInfo | None
    rules: TradingRules | None
    # The price the first market order is expected to pay: the best ask, or the next open in Replay.
    entry_price: Decimal
    freshness: Freshness


def check_new_cycle(market: Market, params: StrategyParams, capital: Decimal) -> Decision:
    """May a new cycle start now? Every refusal says why, with numbers."""
    if not market.freshness.ok:
        return _refuse(
            "stale_data",
            f"market data is stale: {'; '.join(market.freshness.problems)}",
        )
    if problems := params.problems():
        return _refuse("settings", f"settings not accepted: {'; '.join(problems)}")
    if capital <= 0:
        # Possible after a liquidation: nothing is left to trade with.
        return _refuse(
            "no_capital",
            f"the account has no capital left ({usd(capital)} USDC). A person has to decide what to do next",
        )
    asset, rules = market.asset, market.rules
    if asset is None or rules is None or not asset.listed:
        return _refuse("not_listed", f"{market.coin} is no longer listed on the exchange")
    if asset.max_leverage < params.leverage:
        return _refuse(
            "leverage_limit",
            f"the exchange now allows at most {asset.max_leverage}x leverage for {market.coin}, "
            f"the strategy needs {params.leverage}x",
        )

    grid_size = params.grid_size(capital)
    limit = params.max_grid_to_capital * capital
    if grid_size > limit:
        return _refuse(
            "grid_above_limit",
            f"the grid of {usd(grid_size)} USDC is {rounded(grid_size / capital, 2)}x the capital of "
            f"{usd(capital)} USDC, the limit is {rounded(params.max_grid_to_capital, 2)}x. "
            "The limit changes only in the settings",
        )

    first_usdc = target_usdc(grid_size, params)[0]
    first_size = floor_to(first_usdc / Fraction(market.entry_price), rules.size_decimals)
    first_value = first_size * market.entry_price
    if first_value < rules.min_order_value:
        smallest_size = ceil_to(rules.min_order_value / market.entry_price, rules.size_decimals)
        share = first_usdc / Fraction(capital)
        needed = ceil_to(Fraction(smallest_size * market.entry_price) / share, 2)
        return _refuse(
            "first_order_below_minimum",
            f"first order below minimum: {usd(first_value)} USDC after rounding, the exchange "
            f"minimum is {usd(rules.min_order_value)} USDC. Capital of at least {usd(needed)} USDC "
            f"is needed at the current price of {market.entry_price}",
            minimum_capital=str(needed),
        )

    grid = build_grid(market.entry_price, grid_size, params, rules)
    cost = sum((level.cost for level in grid), Decimal(0))
    size = sum((level.size for level in grid), Decimal(0))
    liquidation = liquidation_price(capital, size, cost, rules.maintenance_margin_rate)
    lowest = grid[-1].price
    if liquidation is not None and liquidation >= lowest:
        return _refuse(
            "liquidation_inside_grid",
            f"with the whole grid filled the account would be liquidated at {rounded(liquidation, 3)}, "
            f"inside the grid, which goes down to {lowest}",
        )

    return Decision(
        STARTED,
        f"cycle started: grid of {usd(cost)} USDC in {len(grid)} orders from {market.entry_price} "
        f"down to {lowest}, first order {usd(first_value)} USDC at market",
        {"grid_size": str(grid_size), "entry_price": str(market.entry_price)},
    )


def _refuse(problem: str, text: str, **details: str) -> Decision:
    return Decision(NOT_STARTED, f"cycle not started: {text}", {"problem": problem, **details})

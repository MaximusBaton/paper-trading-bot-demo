"""Command line: docker compose run --rm bot <command>. Run with --help for the list."""

import argparse
import signal
import sys
import threading
import time
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from paperbot import dataset, db, replay, stress
from paperbot.clock import SystemClock
from paperbot.decimals import pct, rounded, usd
from paperbot.engine import Engine, SecondCopy
from paperbot.exchange import TradingRules
from paperbot.freshness import check_freshness
from paperbot.grid import build_grid, formula_price, full_grid, full_grid_loss
from paperbot.hyperliquid import MIN_ORDER_VALUE, PERP_MAX_DECIMALS, PRICE_SIGNIFICANT_FIGURES, HyperliquidInfo
from paperbot.params import StrategyParams
from paperbot.position import Position
from paperbot.risk import liquidation_price
from paperbot.store import DbStore
from paperbot.strategy import Market, check_new_cycle
from paperbot.trader import Trader

COIN = "HYPE"
DATASET = Path("data/hype-15m.json")
DROPS = (Decimal("0.35"), Decimal("0.5"), Decimal("0.6"), Decimal("0.7"))


def main() -> None:
    parser = argparse.ArgumentParser(prog="bot", description="Paper-trading engine. It never sends real orders.")
    commands = parser.add_subparsers(dest="command", required=True)

    grid = commands.add_parser("grid", help="print the grid for an entry price, without network")
    grid.add_argument("--price", type=Decimal, required=True)
    grid.add_argument("--capital", type=Decimal, default=Decimal("10000"))
    grid.add_argument("--size-decimals", type=int, default=2, help="exchange size step (HYPE: 2)")

    commands.add_parser("check", help="read HYPE market data once and show what the bot would do")

    commands.add_parser("run", help="the live paper-trading engine: runs until stopped")

    download = commands.add_parser("download-dataset", help="save the Replay data set")
    download.add_argument("--out", type=Path, default=DATASET)

    replay_command = commands.add_parser("replay", help="run the strategy on saved candles, in seconds")
    replay_command.add_argument(
        "data",
        nargs="?",
        choices=["history", "stress"],
        default="history",
        help="history: the saved real HYPE candles (default); stress: the invented crash",
    )

    args = parser.parse_args()
    if args.command == "grid":
        print_grid(args.price, args.capital, offline_rules(args.size_decimals))
    elif args.command == "check":
        check()
    elif args.command == "run":
        sys.exit(run_live())
    elif args.command == "replay":
        run_replay(args.data)
    elif args.command == "download-dataset":
        data = dataset.download(HyperliquidInfo(), COIN, SystemClock().now())
        dataset.save(data, args.out)
        print(
            f"Saved {len(data.candles)} candles from {data.candles[0].open_time:%Y-%m-%d %H:%M} UTC "
            f"to {data.candles[-1].close_time:%Y-%m-%d %H:%M} UTC and {len(data.funding)} funding rates "
            f"to {args.out}"
        )


def run_live() -> int:
    """The live account on real market data, paper fills only. Stops cleanly on SIGTERM (docker compose stop)."""
    stopping = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stopping.set())

    def pause(seconds: float) -> None:
        stopping.wait(seconds)

    store = DbStore(db.connect(), connect=db.connect)
    engine = Engine(store, HyperliquidInfo(), SystemClock(), COIN)
    try:
        print("Live paper trading started. Real orders: none, ever.", flush=True)
        engine.run(stopping.is_set, pause)
    except SecondCopy as error:
        store.rollback()
        message = f"A second copy of the engine was started and stopped at once: {error}."
        store.insert(
            "events", {"account": "live", "type": "second_copy", "message": message, "occurred_at": SystemClock().now()}
        )
        store.commit()
        print(message, file=sys.stderr)
        return 1
    print("Live paper trading stopped.", flush=True)
    return 0


def run_replay(which: str) -> None:
    data = stress.make() if which == "stress" else dataset.load(DATASET)
    account = "stress" if which == "stress" else "replay"
    connection = db.connect()
    with connection.cursor() as cursor:
        cursor.execute("SELECT * FROM settings WHERE id = 1")
        settings = cursor.fetchone()
        cursor.execute("SELECT start_capital FROM accounts WHERE code = %s", [account])
        capital = cursor.fetchone()
    if settings is None or capital is None:
        raise SystemExit("The database has no settings yet: run the migrations first.")
    started = time.perf_counter()
    trader = replay.run(data, account, StrategyParams.from_row(settings), capital["start_capital"], DbStore(connection))
    seconds = time.perf_counter() - started
    print_summary(trader, data, which, seconds)


def print_summary(trader: Trader, data: dataset.Dataset, which: str, seconds: float) -> None:
    first, last = data.candles[0], data.candles[-1]
    label = "INVENTED stress prices, not market data" if which == "stress" else "saved real HYPE candles"
    print(
        f"Replay ({label}): {first.open_time:%b %d, %Y %H:%M} to {last.close_time:%b %d, %Y %H:%M} UTC, "
        f"{len(data.candles)} candles of 15 minutes, in {seconds:.1f} s."
    )
    print("Settings: read once from the settings table. No order book in Replay: market orders pay a fixed slippage.")
    results = [result for _, result, _ in trader.closed]
    if results:
        number, _, longest = max(trader.closed, key=lambda closed: closed[2])
        average = sum(results, Decimal(0)) / len(results)
        print(
            f"Closed cycles: {len(results)}, closed result {signed(sum(results, Decimal(0)))} USDC, "
            f"average {signed(average)} USDC. Longest: cycle {number}, {duration(longest)}."
        )
    else:
        print("Closed cycles: none.")
    print(f"Fees paid: {usd(trader.total_fees)} USDC. Funding: {signed(trader.total_funding)} USDC.")
    cycle = trader.cycle
    last_close = last.close
    if cycle is not None:
        open_result = cycle.position.size * last_close - cycle.position.cost
        print(
            f"Still open: cycle {cycle.number}, {cycle.filled_levels} of {cycle.params.order_count} orders filled, "
            f"open result {signed(open_result)} USDC at the last close {last_close}."
        )
    print(
        f"Equity at the end: {usd(trader.equity(last_close))} USDC (start {usd(trader.start_capital)}), "
        f"open result included. Largest drawdown: {pct(trader.max_drawdown)} (at candle lows)."
    )
    if trader.hold is not None:
        print(f"Waiting for a person: {trader.hold[1]}. Replay takes no commands, so no new cycle started after that.")


def duration(span: timedelta) -> str:
    hours = int(span.total_seconds() + 1) // 3600
    return f"{hours // 24} days {hours % 24} hours" if hours >= 24 else f"{hours} hours"


def signed(value: Decimal) -> str:
    return f"{'+' if value >= 0 else '−'}{usd(abs(value))}"


def offline_rules(size_decimals: int) -> TradingRules:
    return TradingRules(
        size_decimals=size_decimals,
        price_significant_figures=PRICE_SIGNIFICANT_FIGURES,
        price_max_decimals=PERP_MAX_DECIMALS - size_decimals,
        min_order_value=MIN_ORDER_VALUE,
        maintenance_margin_rate=Decimal("0.05"),
    )


def print_grid(price: Decimal, capital: Decimal, rules: TradingRules) -> None:
    params = StrategyParams()
    grid_size = params.grid_size(capital)
    print(
        f"Grid for entry price {price}, capital {usd(capital)} USDC: grid size {usd(grid_size)} USDC "
        f"({rounded(grid_size / capital, 2)}x of capital)\n"
    )
    print(f"{'order':>5}  {'formula price':>13}  {'order price':>11}  {'size':>9}  {'USDC':>10}")
    levels = build_grid(price, grid_size, params, rules)
    for level in levels:
        formula = rounded(formula_price(price, level.level, params), 4)
        print(f"{level.level:>5}  {formula:>13}  {level.price:>11}  {level.size:>9}  {usd(level.cost):>10}")
    position = Position()
    for level in levels:
        position = position.add(level.price, level.size)
    print(f"\nTotal: {usd(position.cost)} USDC for {position.size} {COIN}")
    print(f"Average price with the whole grid filled: {rounded(position.average_price, 4)}")
    print(f"Take-profit then: {rounded(position.take_profit_price(params.take_profit), 4)}")
    liquidation = liquidation_price(capital, position.size, position.cost, rules.maintenance_margin_rate)
    print(f"Liquidation price then: {'none above zero' if liquidation is None else rounded(liquidation, 4)}")
    theory = full_grid(price, grid_size, params)
    print(f"\nWithout rounding: average price {rounded(theory.average_price, 2)}. Loss of the whole grid,")
    print("before fees and funding, as a share of capital:")
    for drop in DROPS:
        print(f"  price {pct(drop, 0)} below entry: {pct(full_grid_loss(params, drop))}")


def check() -> None:
    clock = SystemClock()
    exchange = HyperliquidInfo()
    asset = exchange.asset_info(COIN)
    if asset is None:
        print(f"The exchange does not list {COIN}.")
        return
    rules = exchange.trading_rules(asset)
    book = exchange.book(COIN)
    now = clock.now()
    candles = exchange.candles(COIN, "1m", now - timedelta(minutes=4), now)
    received = clock.now()
    best_bid, best_ask = book.bids[0], book.asks[0]
    print(
        f"{COIN}: listed {asset.listed}, max leverage {asset.max_leverage}x, size step {asset.size_decimals} decimals"
    )
    print(f"Oracle price {asset.oracle_price}, funding rate this hour {asset.funding_rate}")
    print(
        f"Order book at {book.time:%Y-%m-%d %H:%M:%S} UTC: best bid {best_bid.price} ({best_bid.size}), "
        f"best ask {best_ask.price} ({best_ask.size}), {len(book.bids)} + {len(book.asks)} levels"
    )
    last = candles[-1]
    state = "still open" if last.close_time >= received else "closed"
    print(
        f"Newest 1-minute candle {last.open_time:%H:%M} UTC ({state}): "
        f"open {last.open}, high {last.high}, low {last.low}, close {last.close}"
    )
    freshness = check_freshness(received, book.time, received, last.open_time)
    market = Market(COIN, asset, rules, best_ask.price, freshness)
    decision = check_new_cycle(market, StrategyParams(), Decimal("10000"))
    print(f"\nWith the default settings and 10,000 USDC the bot would decide:\n  {decision.reason}\n")
    print_grid(best_ask.price, Decimal("10000"), rules)


if __name__ == "__main__":
    main()

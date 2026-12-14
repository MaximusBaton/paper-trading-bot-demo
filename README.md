# Paper trading bot demo

A paper-trading bot that turns a written strategy into code — with risk checks, an emergency stop and a reason
logged for every decision. A portfolio demo for people who want their own trading rules automated: it trades a
grid on Hyperliquid's real HYPE market data, on paper only.

The strategy here is an example, not advice. This demo never trades real money, has no exchange keys and no code
that could send an order, and it does not promise any profit: a result on past data says nothing about the future.

## The risk of this strategy

The strategy ([STRATEGY.md](STRATEGY.md)) buys more as the price falls: 12 orders down to 35% below the first one,
each 1.25 times bigger than the one before (a martingale grid). A small bounce is then enough to close the whole
position with a profit, so most cycles end in profit. But when the price keeps falling below the grid, nothing
more is bought and the loss grows with every step down. It stays open until the price comes back, or until a
stop-loss (off by default) or a liquidation closes it.

The loss of one cycle with the default settings, when the whole grid has filled, as a share of the capital at
the start of the cycle (fees and funding left out):

| Price below the first order | Loss |
|---|---|
| 35% (the last grid order) | about 15% |
| 50% | about 35% |
| 60% | about 48% |
| 70% | about 61% |

The Settings page of the admin panel shows the same table for whatever numbers you enter.

On the saved real data (Oct 22 – Dec 13, 2026, 15-minute candles) all 147 closed cycles ended in profit,
+415.06 USDC on 10,000. On the way the account was down **17.5%** at its worst, one cycle stayed open for
**19 days** (18 days 23 hours), and the last cycle was still open when the data ended. A long fall would look very different: the
invented `stress` run below shows one.

## Screenshots

The overview of the Replay account at the end of the saved HYPE history: the price with the grid levels of the last
cycle, equity over the whole run, results.

![Overview with the grid chart](docs/screenshots/overview.png)

The decisions journal: every start, fill, close, refusal and stop, with the reason in numbers.

![Decisions journal](docs/screenshots/decisions.png)

The `stress` run on invented prices: a 60% fall fills the whole grid, and the account falls 47.9% at its worst —
about 48%, as in the table above. The price then has to come back for 25 days before the cycle closes, with
52.44 USDC of funding paid on the way.

![The whole grid filled in the stress run](docs/screenshots/stress.png)

## Try it yourself

You need Docker with Compose. No keys, no account anywhere. **The first build takes several minutes.**

```bash
git clone <this repository> paper-trading-bot-demo
cd paper-trading-bot-demo
cp .env.example .env              # on Linux: set UID and GID in .env to the output of `id -u` and `id -g`
docker compose build
docker compose up -d --wait db
docker compose run --rm app composer install
docker compose run --rm app php artisan key:generate
docker compose run --rm app php artisan migrate --seed
docker compose run --rm bot replay          # the saved real candles: 147 cycles in seconds
docker compose run --rm bot replay stress   # the invented crash
docker compose up -d                        # the admin panel, its queue and scheduler, the live paper bot
```

Open http://localhost:8000 and log in as `admin@example.com` with the password `password`.
Choose the account at the top of the overview: *Live data* (real market data from Hyperliquid's public API,
paper fills), *Replay: HYPE history* or *Stress: invented crash* (invented prices, always labelled so).

Check the Replay independently: `docker compose run --rm app php artisan paper:verify replay`.
Run the checks: see [.github/workflows/ci.yml](.github/workflows/ci.yml); every step is a `docker compose run`
command you can run the same way.

Telegram notifications are written to the log and shown on the Notifications page. To send them to a chat,
set `TELEGRAM_DRIVER=bot`, `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `.env`. The bot only sends: it takes no
commands. The bot is controlled only in the admin panel: Pause, Resume and Emergency stop, each with a confirmation.

## From your rules to code

A client's rules usually come as a few lines of words and numbers. From [STRATEGY.md](STRATEGY.md):

> How the grid is calculated. Order number `i` goes from 0 to 11, `P` is the entry price:
>
> - price of order `i`: `P × (1 − 0.35 × (i / 11)^1.6)`
> - USDC of order `i`: its share `1.25^i / (1.25^0 + 1.25^1 + … + 1.25^11)` of the grid

The same rule in [bot/paperbot/grid.py](bot/paperbot/grid.py):

```python
def weights(params: StrategyParams) -> list[Fraction]:
    """Each order's share of the grid: every next one is (1 + martingale) times bigger."""
    m = 1 + Fraction(params.martingale)
    raw = [m**i for i in range(params.order_count)]
    total = sum(raw)
    return [w / total for w in raw]


def formula_price(entry_price: Decimal, level: int, params: StrategyParams) -> Decimal:
    """The price from the formula, before rounding to exchange rules."""
    with localcontext(prec=PRECISION):
        step = Decimal(level) / Decimal(params.order_count - 1)
        return entry_price * (1 - params.grid_overlap * step**params.density)
```

Every decision says why, in words and numbers. From the Replay journal: "grid order 2 of 12 filled at 76.930:
the candle low 76.707 went below the order price. Average price 77.1890, take-profit 77.6521". What the engine and the admin panel agree on — every table, every rounding
rule — is written down in [docs/contract.md](docs/contract.md).

## What happens when things go wrong

| Situation | What the bot does | Test |
|---|---|---|
| The bot restarts in the middle of a cycle | Position, average price and open orders come back from the database | [`test_t02_60_…`](bot/tests/test_engine.py) |
| It crashes between a fill and saving it | Nothing is half-written: no second entry, no double fill | [`test_t03_61_…`](bot/tests/test_engine.py) |
| It was down for hours | Grid orders the price went through meanwhile are filled from 1-minute candles; take-profit only at the current price | [`test_t05_63_…`](bot/tests/test_engine.py) |
| The exchange is unreachable or rate-limits | Growing pauses, one alert when data stops and one when it is back | [`test_t07_…`](bot/tests/test_exchange.py) |
| The order book is too thin | The order is refused with the reason, not filled at an invented price | [`test_t09_32_…`](bot/tests/test_paper.py) |
| The whole grid has filled and the price keeps falling | No new orders; "grid exhausted", an alert, the loss shown | [`test_t12_…`](bot/tests/test_grid.py) |
| Emergency stop | Grid cancelled, position sold at market, no new cycle until Resume, also after a restart | [`test_t14_70_…`](bot/tests/test_engine.py) |
| Telegram or the admin panel is down | Trading goes on; notifications wait and go out later | [`test_t16_…`](admin/tests/Feature/TelegramTest.php) |

Every situation in the table in [docs/contract.md](docs/contract.md) has a test with its code in the name.

## How paper fills are calculated

- **Market orders** (the first order of a cycle, every sale) walk the live order book level by level, as a real
  market order would, and pay the taker fee (0.045%). If the book cannot take the whole order, it is refused.
- **Grid orders** are limit buys. One fills at its own price when the market went *through* it: the best ask
  below it, or a 1-minute candle low below it. A touch is not enough. They pay the maker fee (0.015%).
- **Funding** is paid every hour on the position held at that moment, at the exchange's actual rate for that hour
  and its oracle price (the last candle close for hours the bot was down).
- **Replay** has no order book: market orders pay a fixed slippage of 0.05%, and inside a candle the worse order of
  prices is assumed (open, low, then high).

Paper is kinder than real trading. A real limit order waits in a queue and may not fill when the price only just
goes through it; a real market order moves the book; real orders take time to reach the exchange; a real
liquidation can end worse than the simple one here. Treat every paper result as an upper bound.

## How it is verified

The code was written by AI (Claude) and is checked by tests, not by a line-by-line review:

- **Tests.** The engine: pytest on saved real exchange answers with the network blocked and the clock frozen,
  `mypy --strict`, ruff, pip-audit. The admin panel: PHPUnit, Larastan at level 7 without a baseline, Pint,
  `composer audit`. Tests that need a database run on MySQL 8.4 in Docker, on the schema from the migrations.
- **An independent recalculation.** `php artisan paper:verify` is separate code in PHP. It calculates every fill,
  fee, funding payment, cycle total and equity point again from the stored source data — the order book levels
  and candles each fill used — and does not use the engine's totals. A test changes one stored value and checks
  that it is found. It runs in CI, once a day, and from the Reconciliation page.
- **The same Replay twice.** CI runs the Replay on the same saved candles twice and checks that the results are
  identical, then checks each run with `paper:verify`.
- **A live run.** The engine ran on live market data with restarts, a second copy, a database outage and an
  emergency stop, then about 8 hours overnight on its own, without a restart or an error; `paper:verify live`
  found no differences.

Not verified: running for days or weeks. The longest unattended live run was about 8 hours, the night of
Dec 13, 2026.

## Going live

Not in this repository, on purpose: there is no code here that signs requests or sends orders, and no setting
that turns it on. In a real project the bot runs on the client's own server with the client's own API key, which
may trade but not withdraw.

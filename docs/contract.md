# Contract between the engine and the admin panel

The trading engine (`bot/`, Python) and the admin panel (`admin/`, Laravel) never call each other.
They share one MySQL 8.4 database, and this file says who writes what and what each field means.

- The admin panel owns the schema: every table is created by its migrations (`admin/database/migrations`).
  The engine never creates or changes tables.
- The engine makes every trading decision. The admin panel shows them, sends notifications,
  stores settings and commands, and checks the engine's arithmetic independently.

## Database users

| User | Rights |
|---|---|
| Admin panel (`DB_USERNAME`) | Everything on its database: it runs the migrations, and a migration grants the engine its rights. |
| Engine (`ENGINE_DB_USERNAME`) | Only the list below, granted by `2026_12_13_000004_grant_engine_privileges.php`. |

Engine rights, table by table:

| Table | Engine may |
|---|---|
| `accounts`, `settings` | read |
| `bot_commands` | read; change only `status`, `result`, `handled_at` |
| `engine_state`, `candles`, `cycles`, `orders` | read, add, change, delete |
| `fills`, `funding_payments`, `ledger_entries`, `decisions`, `events`, `equity_points` | read, add, delete (never change a written row) |

The engine cannot create or alter tables, change settings, add commands, mark notifications as sent,
or read the admin panel's own tables (users, sessions, jobs). A test checks this:
`bot/tests/test_database.py`.

## Accounts

Every row the engine writes belongs to an account, and the account is part of every unique key.

| Account | What it is |
|---|---|
| `live` | Real Hyperliquid market data, paper trades. |
| `replay` | Saved real 15-minute HYPE candles, run in seconds. |
| `stress` | Invented prices: a 60% fall without bounces, then a slow recovery. Always labelled as invented. |

- Running Replay again deletes only the rows of its own account. The live account is never touched.
- Amounts of different accounts are never added together anywhere.
- Replay accounts send no Telegram notifications and take no commands. Control buttons exist only for `live`.
- Replay records carry the time of the candles they come from, not the time of the run.

## Conventions

- **Numbers.** Prices, sizes, money and rates are `DECIMAL(36,18)` in the database, `Decimal` in Python,
  strings with `bcmath` in PHP. No floats anywhere, including JSON: in JSON columns numbers are strings.
- **Time.** UTC everywhere. `DATETIME(3)`: milliseconds, like the exchange. Both parts open their
  MySQL sessions with `time_zone = '+00:00'`.
- **Booleans** are `TINYINT(1)`: 0 or 1.

## Rounding and prices

These rules decide the numbers, so the independent check (`php artisan paper:verify`) uses them too.

- **Grid formula.** Order `i` from 0 to `n − 1`, entry price `P`:
  price `P × (1 − overlap × (i / (n − 1))^density)`, USDC `grid size × m^i / (m^0 + … + m^(n−1))`, `m = 1 + martingale`.
- **P** is the average fill price of the first market order (order 0), not the last trade price.
- **Order prices** are rounded **down** to a valid Hyperliquid price: at most 5 significant figures and at most
  `6 − szDecimals` decimals (whole numbers are always valid). For HYPE (`szDecimals` = 2) that is at most 4 decimals.
- **Checking a grid price without powers of 1.6.** With `density = a / b` (1.6 = 8 / 5), a price `p` is at or
  below the formula exactly when `((P − p) / (overlap × P))^b ≥ (i / (n − 1))^a`. The grid price is the highest
  valid price that passes, so the next valid price above it must fail. Only multiplication is needed.
- **Order sizes** are rounded **down** to `szDecimals` (HYPE: 0.01), so the whole grid never costs more
  than the grid size (1x of capital with the default settings).
- **Take-profit price** = average entry price × (1 + take profit), rounded **up** to 8 decimals:
  never below the 0.6% target. It is recalculated after every fill.
- **Smallest order:** 10 USDC (Hyperliquid docs, error `MinTradeNtl`).
- **Maintenance margin:** half of the initial margin at the maximum leverage (Hyperliquid docs, "Liquidations").
  For HYPE at 10x it is 5%.
- **Liquidation price** of the long position, cross margin: `(position cost − capital) / (position size × (1 − maintenance margin))`,
  where capital already includes fees and funding paid. None when the result is not above zero.

## Market data

Public `POST https://api.hyperliquid.xyz/info`, no keys. Only this address; there is no code to send orders.

| Request | How often | Weight |
|---|---|---|
| `l2Book` (order book) | every 2 s | 2 |
| `candleSnapshot`, a few recent 1-minute candles | every 10 s | 20, plus up to 20 for the returned candles |
| `metaAndAssetCtxs` (oracle price, funding rate, leverage limit, listing) | every 60 s | 20 |

That is at most 320 of the 1200 weight per minute the exchange allows (`bot/paperbot/polling.py`).
The docs do not say how much weight each 60 candles add; the count above assumes the worst: a full 20.

**When data is stale** the bot does not start a new cycle and does not fill anything (T08):

| Data | Limit | Why |
|---|---|---|
| Order book | older than **10 s** by the exchange's own time stamp | it is read every 2 s: five reads missed |
| 1-minute candles | no answer for **30 s** | they are read every 10 s: three reads in a row missed |
| Newest 1-minute candle | started more than **2 minutes** ago | it must be the current or the previous minute |

**Exchange failures** (no connection, HTTP 429, 5xx): pauses of 2, 4, 8, 16, 32, then 60 seconds between
tries, one event when data stops and one when it comes back (T07).

## Tables

### `accounts` — written by migrations

| Column | Meaning |
|---|---|
| `code` | `live`, `replay` or `stress`. |
| `name`, `description` | For people. |
| `start_capital` | Capital at the start, USDC (paper). |
| `is_fictional` | 1 for `stress`: its prices are invented. |

### `settings` — written by the admin panel, read by the engine

One row, `id` = 1. The engine reads it when a cycle starts and keeps a copy in `cycles.params`:
new settings apply from the next cycle.

| Column | Default | Meaning |
|---|---|---|
| `deposit_fraction` | 0.1 | Share of capital the bot uses as margin at the start of a cycle. |
| `leverage` | 10 | Leverage. Grid size = capital × deposit_fraction × leverage. |
| `max_grid_to_capital` | 1 | Limit on grid size as a multiple of capital (T13). Raised only here, on purpose. |
| `order_count` | 12 | Orders in the grid: 1 at market and the rest as limit orders. |
| `grid_overlap` | 0.35 | From the first order price to the last one. |
| `martingale` | 0.25 | Every next order is 1 + martingale times bigger. |
| `density` | 1.6 | Above 1: orders closer together near the entry. |
| `take_profit` | 0.006 | Above the average entry price, before fees. |
| `stop_loss` | empty | Optional. Share below the **first order** price; must be bigger than `grid_overlap`. |
| `taker_fee`, `maker_fee` | 0.00045, 0.00015 | Hyperliquid base tier, checked 13.12.2026. |
| `drawdown_alert_1`, `drawdown_alert_2` | 0.1, 0.2 | Drawdown alerts (T19). |
| `drawdown_block` | 0.3 | From this drawdown no new cycle starts until a person allows it (T19). |
| `replay_slippage` | 0.0005 | Replay has no order book: market orders pay this much worse than the candle price. |

### `bot_commands` — added by the admin panel and Telegram, handled by the engine

Only for the live account. The engine reads new commands every second and handles each one once.
Until then the admin panel shows the command as requested, not as done (T18).

| Column | Meaning |
|---|---|
| `command` | `pause`, `resume` or `emergency_stop`. |
| `source`, `requested_by` | `admin` or `telegram`, and who: the admin's email or the Telegram chat. |
| `status` | `requested` → `done` or `refused`. Only the engine changes it. |
| `result` | What the engine did, in words. |
| `requested_at`, `handled_at` | When. |

### `engine_state` — written by the engine, one row per account

| Column | Meaning |
|---|---|
| `status` | `running`, `paused` or `stopped`. The admin panel shows `offline` itself when `heartbeat_at` is old. |
| `hold_reason`, `hold_message` | Why no new cycle starts, as a code and in words, until a person allows it. |
| `heartbeat_at` | Updated every 5 s. Older than 30 s: the admin panel shows `offline` and warns (T17). |
| `book_at`, `candles_at` | When the newest order book and candles arrived. |
| `exchange_ok` | 0 while market data is failing. |
| `equity_peak` | Highest equity so far: drawdown is measured from it. |
| `drawdown_base` | After a person lifts the 30% block, drawdown alerts count from equity at that moment. |
| `drawdown_alerted` | The highest drawdown alert already sent. |
| `close_pending` | 1 when an emergency stop could not close the position yet and keeps trying. |

### `candles` — written by the engine

1-minute candles in live mode, 15-minute candles in Replay. Unique per account, interval and `open_time`.
`open`, `high`, `low`, `close`, `volume` as the exchange sent them.

### `cycles` — written by the engine

A cycle starts with a market buy and ends when the whole position is closed.

| Column | Meaning |
|---|---|
| `number` | 1, 2, 3 … per account. |
| `status`, `close_reason` | `open` or `closed`; closed by `take_profit`, `stop_loss`, `emergency_stop` or `liquidation`. |
| `started_at`, `ended_at` | When. |
| `capital_at_start`, `grid_size` | Equity when the cycle started, and the grid built from it. |
| `params` | Copy of the settings used by this cycle, numbers as strings. |
| `entry_price` | P: the average fill price of the first market order. |
| `filled_levels` | How many of the grid orders have filled. |
| `position_size`, `position_cost` | HYPE bought and USDC paid, without fees. |
| `average_price` | `position_cost / position_size`. |
| `take_profit_price`, `liquidation_price`, `stop_price` | Current levels; liquidation empty when there is none. |
| `fees`, `funding` | Paid in this cycle (funding: + received, − paid). |
| `result` | When closed: sale − cost − fees + funding. |
| `max_drawdown` | The largest open loss during the cycle, USDC. |
| `grid_exhausted_at` | When the last grid order filled (T12). |

### `orders` — written by the engine

Grid orders (levels 0 … n − 1) and the market orders that close a cycle (no level).
A level of a cycle exists once: unique per account, cycle and level.

`side` buy/sell, `type` market/limit, `purpose` (`entry`, `grid`, `take_profit`, `stop_loss`, `emergency_stop`,
`liquidation`), `price` (limit orders), `size`, `status` (`open`, `filled`, `cancelled`, `rejected`),
`status_reason` in words, `placed_at`, `closed_at`.

### `fills` — written by the engine

One fill per order. A grid level of a cycle fills once (T01): unique per account, cycle and level.

| Column | Meaning |
|---|---|
| `price`, `size`, `notional` | Fill price (average over book levels for a market order), size, price × size. |
| `liquidity`, `fee_rate`, `fee` | `taker` for market orders, `maker` for grid limit orders; fee = notional × rate. |
| `filled_at` | When. |
| `trigger` | What filled it: the order book, a 1-minute candle, or a Replay candle. |
| `source` | The data the fill was calculated from, so `paper:verify` can calculate it again: the book levels used, or the candle, and the slippage in Replay. |

### `funding_payments` — written by the engine

Hourly, while a position is open at the moment of payment; once per hour (unique per account and hour).
Amount = −(position size × price × rate): a long pays when the rate is positive.
`price_source` is `oracle` (from `metaAndAssetCtxs`) or `candle_close` where no oracle price exists
(Replay, hours the bot was down). Both the price and its source are stored.

### `ledger_entries` — written by the engine

Every change of the account's money: `fee`, `funding`, `trade_result` (sale − cost when a cycle closes).
`reference` names what caused it and is unique per account, so nothing is booked twice.
`balance_after` = start capital + all entries so far.
Equity = start capital + closed results − fees ± funding + open result of the current position.

### `decisions` — written by the engine

The journal: every decision with its reason in words, including refusals
("cycle not started: first order below minimum …"). `details` holds the numbers.

### `events` — written by the engine, marked by the admin panel

Things the owner should hear about. The admin panel turns live-account events into notifications and sets
`notified_at`; Replay events are never sent.

### `equity_points` — written by the engine

Equity and drawdown over time, for the chart: once a minute live, once a candle in Replay.

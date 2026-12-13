# Contract between the engine and the admin panel

The trading engine (`bot/`, Python) and the admin panel (`admin/`, Laravel) never call each other.
They share one MySQL 8.4 database. This file says who writes what, what each field means,
and how every number is calculated, so the admin panel can check the engine's arithmetic on its own
(`php artisan paper:verify`).

- The admin panel owns the schema: every table is created by its migrations (`admin/database/migrations`).
  The engine never creates or changes tables.
- The engine makes every trading decision. The admin panel shows them, sends notifications,
  stores settings and commands, and recalculates every trade independently.

## Situations the bot must handle

Each has a test with its code in the test's name.

| Code | Situation | What the bot does |
|---|---|---|
| T01 | A grid level is reached and the price hovers around it | The order fills once |
| T02 | The bot restarts in the middle of a cycle | Position, average price and open orders are restored from the database |
| T03 | A crash between a fill and saving it | No second entry and no double fill: a fill is saved in one transaction |
| T04 | A second copy of the bot is started | It says so and exits |
| T05 | The bot was down for hours | Grid orders the price passed meanwhile are filled from 1-minute candles; take-profit only at the current price |
| T06 | Down longer than the 1-minute candle history | The bot pauses and asks a person |
| T07 | The exchange is unreachable, rate-limited or failing | Growing pauses, one alert when it fails and one when it recovers |
| T08 | The exchange answers, but the data is old | No new cycle and no fills; a warning |
| T09 | The order book is too thin | The market order is refused with the reason, not filled at an invented price |
| T10 | The first order is below the exchange minimum after rounding | No cycle; the reason names the capital needed |
| T11 | The price passes several levels within seconds | All passed levels fill; average price and take-profit are right |
| T12 | The whole grid has filled and the price keeps falling | No new orders; "grid exhausted", an alert, the loss and funding paid are shown |
| T13 | Settings riskier than allowed: grid above 1x of capital, or liquidation inside the grid | No cycle; the reason with numbers. The limit changes only in the settings |
| T14 | Emergency stop | Grid orders cancelled, position closed at market, no new cycles; survives a restart; pressing again is harmless |
| T15 | — | Dropped: the Telegram bot only sends notifications and reads nothing, so a stranger has nothing to send it. The bot is controlled only in the admin panel |
| T16 | Telegram or the admin panel is down | Trading goes on; notifications wait in the queue |
| T17 | The engine crashed or hangs | The admin panel notices the old heartbeat, shows `offline` and warns |
| T18 | A command is sent but not handled yet | Shown as requested, not as done; each command runs once |
| T19 | Drawdown reaches 10%, 20%, 30% | One alert per level; from 30% no new cycle until a person allows it |
| T20 | The optional stop-loss is on | The position is closed through the order book, the loss recorded, the next cycle waits for a person |
| T21 | The exchange lowers HYPE's leverage limit below 10x or removes HYPE | No new cycle; an alert |

## Database users

| User | Rights |
|---|---|
| Admin panel (`DB_USERNAME`) | Everything on its database: it runs the migrations, and a migration grants the engine its rights. |
| Engine (`ENGINE_DB_USERNAME`) | Only the list below, granted by `2026_12_13_000004_grant_engine_privileges.php`. |

| Table | Engine may |
|---|---|
| `accounts`, `settings` | read |
| `bot_commands` | read; change only `status`, `result`, `handled_at` |
| `engine_state`, `candles`, `cycles`, `orders` | read, add, change, delete |
| `fills`, `funding_payments`, `ledger_entries`, `decisions`, `events`, `equity_points` | read, add, delete (never change a written row) |

The engine cannot create or alter tables, change settings, add commands, mark notifications as sent,
or read the admin panel's own tables (users, sessions, jobs). Test: `bot/tests/test_database.py`.
The engine deletes rows only to rerun a Replay account, never rows of the live account.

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

## Numbers and time

- **Numbers.** Prices, sizes, money and rates are `DECIMAL(36,18)` in the database, `Decimal` in Python,
  `BcMath\Number` in PHP. No floats anywhere, including JSON: in JSON columns numbers are strings.
- **Precision.** The engine calculates with 50 significant digits, set once for the whole engine
  (`bot/paperbot/__init__.py`). Every stored value is exact, with at most 18 decimals.
  Where a division gives more decimals, the rule for that value below says how it is rounded.
- **Time.** UTC everywhere. `DATETIME(3)`: milliseconds, like the exchange. Both parts open their
  MySQL sessions with `time_zone = '+00:00'`.
- **Booleans** are `TINYINT(1)`: 0 or 1.

## The grid

- **Formula.** Order `i` from 0 to `n − 1`, entry price `P`:
  price `P × (1 − overlap × (i / (n − 1))^density)`, USDC `grid size × m^i / (m^0 + … + m^(n−1))`, `m = 1 + martingale`.
  Grid size = capital at the start of the cycle × `deposit_fraction` × `leverage`, rounded down to 8 decimals.
- **Order 0 is the market order that opened the cycle.** It is a fill, not a plan: its size and cost are those
  of the fill and are never recalculated. Its cost, slippage included, is at most its share of the grid
  (see "Market orders" below).
- **P** is the average fill price of order 0: its notional ÷ its size, truncated to 18 decimals.
  The same stored value is used in memory, in the database, after a restart and by `paper:verify`.
- **Orders 1 … n − 1** are limit buys, calculated from P when the cycle starts:
  - price: rounded **down** to a valid Hyperliquid price — at most 5 significant figures and at most
    `6 − szDecimals` decimals (whole numbers are always valid). For HYPE (`szDecimals` = 2): at most 4 decimals;
  - size: its USDC ÷ its price, rounded **down** to `szDecimals` (HYPE: 0.01). So the grid never costs more
    than the grid size.
- **Checking a grid price without powers of 1.6.** With `density = a / b` (1.6 = 8 / 5), a price `p` is at or
  below the formula exactly when `((P − p) / (overlap × P))^b ≥ (i / (n − 1))^a`. The grid price is the highest
  valid price that passes; the next valid price above it fails. Only multiplication is needed.
  Density has at most 2 decimals, so `b` is at most 100.

## Market orders

Live mode only; Replay has no order book (see "Replay").

- **Buying order 0.** The budget is order 0's share of the grid. The order takes the asks from the best price up;
  at each level it takes that level's whole size, or as much as the rest of the budget buys, rounded down to the
  size step, and stops there. So the cost never exceeds the budget.
- **Selling the position** (take-profit, stop-loss, liquidation, emergency stop) takes the bids from the best
  price down until the whole position is sold.
- **Notional** = the exact sum of price × size over the book levels used. **Fill price** = notional ÷ size,
  truncated to 18 decimals. **Fee** = notional × taker fee, exact.
- **Not enough volume (T09).** If the levels the exchange shows cannot fill the order, or that side of the book
  is empty, the order is refused with the reason and nothing is filled. A refused closing order leaves the
  position open; the bot tries again with the next order book.

## Limit orders (the grid)

- A grid order fills when the market went **through** its price, never on a touch:
  the best ask is **below** the order price, or the low of a 1-minute candle is **below** it.
- A 1-minute candle counts only if it started after the minute in which the order was placed:
  that minute's low may have come before the order existed.
- Fill price = the order price. **Notional** = price × size, exact. **Fee** = notional × maker fee, exact.
- A grid level of a cycle fills once (T01).

## Take-profit, stop-loss, liquidation

- **Take-profit price** = average entry price × (1 + `take_profit`), rounded **up** to 8 decimals:
  never below the target. It is recalculated after every fill.
  Live, take-profit is reached when selling the whole position in the current order book gives an average price
  at or above it. Before closing, the bot reads fresh 1-minute candles and fills any grid levels the price passed
  since the last read; then it recalculates take-profit and checks again.
- **Stop-loss price** (optional) = P × (1 − `stop_loss`), rounded **down** to 8 decimals. It is below the last grid
  order (the settings require it). Before a stop closes the position, every grid level the price passed is filled.
- **Liquidation price** of the long position, cross margin (Hyperliquid docs, "Liquidations"):
  `(position cost − cash) / (position size × (1 − maintenance margin))`, rounded **up** to 8 decimals, where
  cash = start capital + closed results − fees ± funding so far. None when it is not above zero.
  Maintenance margin = half of the initial margin at the maximum leverage: 5% for HYPE at 10x.
  When the price reaches it, the position is closed like a stop (through the order book live, by the Replay rule
  in Replay), the loss is recorded, and no new cycle starts until a person allows it. This is simpler than the
  exchange's real liquidation, which can end worse.
- **A stop or liquidation that was reached stays reached.** Live, if the order book cannot take the position, the
  bot sells again with every next order book until the position is closed, even if the price comes back above
  the trigger meanwhile. If both prices were reached, the higher one counts: on the way down it came first.
- **Smallest order:** 10 USDC (Hyperliquid docs, error `MinTradeNtl`).

## Funding

- Paid every full hour on the position held at that moment: the fills with `filled_at` at or before the funding
  time. No position, no payment. Once per hour, also after a restart (unique per account and hour).
- **Amount** = −(position size × price × rate): a long pays when the rate is positive. Exact; if it ever needs more
  than 18 decimals, it is truncated toward zero.
- **Rate** = the actual rate of that hour from `fundingHistory`, not the current estimate from `metaAndAssetCtxs`.
- **Price**, with its source stored next to it:
  - live: the oracle price (`oraclePx`) from the first `metaAndAssetCtxs` answer read after the full hour, within
    its first 2 minutes (`oracle`);
  - where there is no oracle price (Replay, hours the bot was down, no such answer 5 minutes after the hour): the
    close of the last candle that ended before the funding time (`candle_close`). Live this is the 1-minute candle
    that ends just before the hour, or, where the exchange no longer has 1-minute candles, the 1-hour candle that
    ends at the same moment; the candle used is saved in `candles`. In the very first candle of a data set, its
    open (`candle_open`).
- **Which cycle.** The payment belongs to the cycle that held the position at the funding time, even when that
  cycle has closed before the payment was handled (live: the rate is known only after the hour). The closed
  cycle's `funding` and `result` are then calculated again with it. Live, the ledger entry is booked when the
  payment is handled; `funding_time` is the rate's own time.

## Replay

- **Settings** are read from the `settings` table once, when the run starts. The numbers in the README are for the
  default settings.
- **Data.** `replay`: the saved data set (the last 5000 closed 15-minute HYPE candles and the hourly funding rates
  of the same period). `stress`: invented candles made by `bot/paperbot/stress.py` — eight flat candles at 100,
  a fall without bounces through 65 and 50 to 40 over 7 days, then a slow, steady return to 100 over 30 days,
  with the base funding rate of 0.00125% every hour.
- **No order book**, so market orders pay a fixed slippage (`replay_slippage`, 0.05%) instead.
  Prices with slippage are rounded to 8 decimals against the bot: up when buying, down when selling.
- **Inside a candle** the order of prices is unknown, so Replay assumes the worse order: open, then low, then high.
  1. **Open.** A new cycle starts at the open: order 0 at open × (1 + slippage), size = its share ÷ that price,
     rounded down to the size step.
  2. **Funding** due within the candle is paid on the position held after the open.
  3. **Low.** Every grid order whose price is above the low fills at its own price
     (in the candle where the cycle started, too). Then, if the low reached the stop-loss or the liquidation price
     (the higher of them first), the position is closed at that price × (1 − slippage), or at the open × (1 − slippage)
     if the candle opened below it. A stop and a take-profit in the same candle: the stop counts.
  4. **High.** Take-profit fills when high × (1 − slippage) is at or above the take-profit price, at the take-profit
     price — but not in a candle where the cycle started or a grid order filled.
- **Times** come from the candles: order 0 at the candle's open time; fills, closes and the equity point inside a
  candle at its close time.
- A cycle still open at the end of the data stays open. Its open loss is part of equity and of the totals.
- From 30% drawdown no new cycle starts until a person allows it (T19). Replay takes no commands, so after that
  it only holds the open position until the data ends; the journal says so.

## Drawdown

- **Lowest price held.** The open position counts at the lowest price it was held at, before any close in the same
  moment: in Replay the candle low (also in the candle where the cycle closes), or, in a candle where a stop or
  liquidation sold the position, the sale price; live, the best bid and the lows of the 1-minute candles that count
  for the cycle, and the sale price of a stop or liquidation.
- **Largest open loss of a cycle** (`cycles.max_drawdown`, USDC) = position cost − position size × that price.
- **Drawdown of the account** = (highest equity before this moment − equity at that price) ÷ that highest equity.
  The highest equity starts at the start capital and rises only with equity at a candle close (Replay) or at the
  once-a-minute equity point (live). The largest one so far is `engine_state.max_drawdown`, truncated to
  18 decimals: the admin panel and the Replay summary show this number. It is larger than the largest
  `equity_points.drawdown`, which is measured at closes.
- **Alerts** (T19) use the same drawdown, also on the candle where a cycle closes.

## Market data

Public `POST https://api.hyperliquid.xyz/info`, no keys. Only this address; there is no code to send orders.

| Request | How often | Weight |
|---|---|---|
| `l2Book` (order book) | every 2 s | 2 |
| `candleSnapshot`, a few recent 1-minute candles | every 10 s | 20, plus up to 20 for the returned candles |
| `metaAndAssetCtxs` (oracle price, leverage limit, listing) | every 60 s | 20 |
| `fundingHistory` (the rate of the hour just paid) | once an hour | 20, plus up to 20 for the returned rates |

The busiest minute weighs at most 360 of the 1200 per minute the exchange allows (`bot/paperbot/polling.py`).
The docs do not say how much weight each 60 candles or 20 rates add; the count above assumes the worst: a full 20.

**When data is stale** the bot starts no cycle and fills nothing (T08):

| Data | Limit | Why |
|---|---|---|
| Order book | older than **10 s** by the exchange's own time stamp | it is read every 2 s: five reads missed |
| 1-minute candles | no answer for **30 s** | they are read every 10 s: three reads in a row missed |
| Newest 1-minute candle | started more than **2 minutes** ago | it must be the current or the previous minute |

**Exchange failures** (no connection, HTTP 429, 5xx): pauses of 2, 4, 8, 16, 32, then 60 seconds between
tries, one event when data stops and one when it comes back (T07).

## Live engine

`docker compose up -d bot` runs `bot run`: the live account on real market data, paper fills only. It stops
cleanly on `docker compose stop bot`.

- **One copy only** (T04). The engine holds the MySQL lock `GET_LOCK('<database>:paperbot-live')` on its
  connection. A second copy gets no lock, writes a `second_copy` event and exits with code 1. MySQL releases the
  lock when the process or its connection dies.
- **One pass a second.** Commands; the order book every 2 s; 1-minute candles every 10 s (closed ones are saved in
  `candles`); exchange metadata every 60 s; a trading step with every new order book; funding after each full
  hour; an equity point once a minute at the best bid; the state row with the heartbeat.
- **One transaction per pass.** After any error in a pass everything it wrote is rolled back, the state is read
  again from the database and the pass is over (T03): the engine never goes on with what its memory says. An
  `engine_error` event says what happened, once per distinct error. An exchange error inside a pass counts as an
  exchange failure (T07); for example, when fresh 1-minute candles cannot be read before a take-profit, nothing
  closes and the next order book tries again.
- **MySQL goes away** (restart, network): the engine tries to connect again with pauses of 1, 2, 4 … up to 30 s,
  takes the lock again and reads the state. MySQL itself drops whatever was not committed, so nothing is written
  twice.
- **Catching up** (T05). `engine_state.processed_until` is the last moment market data was handled. When fresh
  data comes more than 2 minutes after it (a restart, a long exchange failure), the engine first goes through the
  1-minute candles since then, in time order with the funding rates:
  - a grid order whose price a candle's low went below fills at its own price, at the candle's close time
    (`trigger` `candle_1m`); not in the candle of the minute the cycle started;
  - funding is paid for every hour with a position, at `candle_close`;
  - a stop-loss or liquidation price reached meanwhile stays reached: the position is sold through the current
    order book, at the current price, not at that price;
  - no take-profit after the fact: it is checked only at the current price.

  A `caught_up` decision names the time without data, the fills and the payments.
- **Longer than the 1-minute history** (T06): the exchange keeps the last 5000 1-minute candles. If they do not
  reach back to `processed_until` and a position is open, the engine stops (`hold_reason` `downtime`, a decision
  and an event) and does nothing until a person sends Resume: no fills, no funding, `processed_until` stays. After
  Resume (`gap_accepted` until the catch-up is done, so a restart does not ask again) it catches up with the
  candles there are, pays funding for every hour (1-hour candles give the prices) and names the time without
  1-minute data in the journal. An emergency stop in that state also catches up, then sells. Without a position
  there is nothing to decide and the engine goes on.
- **Commands** (T18): read every second, oldest first. Each is handled once, in the same transaction as what it
  does: `status` `done` or `refused`, `result` in words, `handled_at`.
  - `pause`: no new cycle; the current one runs to its end. A pause stays a pause after a restart.
  - `resume`: lifts a pause and a hold (stop-loss, liquidation, 30% drawdown, emergency stop, downtime). After the
    30% hold, drawdown alerts count from equity at that moment (`drawdown_base`). Refused while an emergency stop
    is still selling. A cycle still starts only when the usual checks pass (T10, T13, T21, fresh data).
  - `emergency_stop` (T14): grid orders cancelled at once (`status_reason` `emergency stop`), new cycles
    forbidden (`hold_reason` `emergency_stop`), the position sold at market with the next order book. If the
    exchange is down or the book too thin, every next order book tries again (`close_pending` 1). Pressing again:
    "already stopped: nothing changed".

## Settings

One row in `settings` (`id` = 1), written by the admin panel. The engine reads it when a cycle starts and keeps a
copy in `cycles.params`: new settings apply from the next cycle. Values outside these limits stop a new cycle with
the reason (`bot/paperbot/params.py`); the admin panel refuses them too. Percentages are stored as fractions:
0.6% is 0.006.

| Column | Default | Allowed | Meaning |
|---|---|---|---|
| `deposit_fraction` | 0.1 | 0.1% … 100% | Share of capital used as margin at the start of a cycle. |
| `leverage` | 10 | 1 … 40, whole | Grid size = capital × deposit_fraction × leverage. 40x is Hyperliquid's highest limit; HYPE's own is checked live (T21). |
| `max_grid_to_capital` | 1 | 0.1 … 10 | Limit on grid size as a multiple of capital (T13). Raised only here, on purpose. |
| `order_count` | 12 | 2 … 50, whole | Orders in the grid: 1 at market, the rest limit orders. |
| `grid_overlap` | 0.35 | 1% … 90% | From the first order price to the last one. |
| `martingale` | 0.25 | 0% … 100% | Every next order is 1 + martingale times bigger. |
| `density` | 1.6 | 0.5 … 3, at most 2 decimals | Above 1: orders closer together near the entry. |
| `take_profit` | 0.006 | 0.1% … 10% | Above the average entry price, before fees. |
| `stop_loss` | empty | empty, or above `grid_overlap` up to 95% | Share below the **first order** price. |
| `taker_fee`, `maker_fee` | 0.00045, 0.00015 | 0% … 1%, at most 6 decimals | Hyperliquid base tier, checked Dec 13, 2026. |
| `drawdown_alert_1`, `drawdown_alert_2` | 0.1, 0.2 | 1% … 99%, growing | Drawdown alerts (T19). |
| `drawdown_block` | 0.3 | 1% … 99%, above both alerts | From this drawdown no new cycle until a person allows it (T19). |
| `replay_slippage` | 0.0005 | 0% … 1%, at most 6 decimals | Replay only: market orders pay this much worse than the candle price. |

## Independent check: `paper:verify`

`php artisan paper:verify [live|replay|stress]` (admin panel, PHP, `admin/app/Verification/AccountCheck.php`)
calculates the account again from the stored source data, with exact decimal arithmetic, and does not use the
engine's totals. It runs once a day at 03:00 UTC and saves every run in `verification_runs`. Any difference is a
problem named by its fill, funding payment, cycle, ledger entry or equity point; then the command exits with 1.

It walks the ledger in order, because every fill and funding payment moves the cash once, and checks:

- **Order 0:** capital at the start = the cash then; grid size; live: the walk through the stored ask levels within
  the budget, size, notional and price; Replay: open + slippage rounded up, size rounded down. The candle in the
  source must be the stored candle, and the time must be the candle's.
- **Every grid order:** the price is the highest valid exchange price that passes the exact check in "The grid",
  and the next valid price above it fails; size by its share, rounded down.
- **Grid fills:** at the order's own price; the best ask below it, or a 1-minute low below it in a candle that
  started after the order's minute, or the Replay candle low below it.
- **Sales:** the whole position; live: the walk through the stored bid levels; Replay: take-profit at its price when
  the high minus slippage reaches it, stop-loss or liquidation at the trigger or the open minus slippage, with the
  trigger calculated again (liquidation from the cash at that moment).
- **Fees** = notional × the cycle's fee rate. **Funding** = −(position at that time × price × rate); without an
  oracle price, the price is the close of the previous stored candle.
- **Ledger:** every balance; every fill and payment booked once; trade result = sale − cost.
- **Cycles:** position, average and take-profit price, stop and liquidation price, fees, funding, result, status,
  order statuses, when the grid was exhausted.
- **Equity points:** cash + position × price − cost at that moment, and the drawdown from the highest equity;
  in Replay the price is the candle close.

It also looks for what should have happened but did not:

- **Replay** (it walks the candles as Replay does: open, low, high): a candle with no open cycle where none started
  and the journal has no reason (`cycle_not_started`) and no person is awaited (after a stop-loss, a liquidation or
  the 30% drawdown); a grid order the low went below that did not fill; a stop-loss or liquidation price the low
  reached that did not close the cycle; a take-profit the high reached that did not close it. On the way it
  calculates each cycle's `max_drawdown` and the account's `engine_state.max_drawdown` (see "Drawdown").
- **Every account:** each full hour with an open position has a funding payment for that cycle, also when the cycle
  closed before the payment was booked. The data ends at the last candle's close (Replay) or the last heartbeat
  (live); an hour that started less than 15 minutes before that end is not required yet.

What it cannot calculate again: the oracle price and the funding rate (they are stored as the exchange gave them);
the price of a live equity point (the best bid of that moment; order books are stored only with fills); the
liquidation trigger of a live sale (the price may have been reached by a 1-minute candle between order books).

## Tables

### `accounts` — written by migrations

| Column | Meaning |
|---|---|
| `code` | `live`, `replay` or `stress`. |
| `name`, `description` | For people. |
| `start_capital` | Capital at the start, USDC (paper). |
| `is_fictional` | 1 for `stress`: its prices are invented. |

### `bot_commands` — added by the admin panel, handled by the engine

Only for the live account, and only from the admin panel (Pause, Resume, Emergency stop, each with a confirmation).
Only users with `users.is_admin` = 1 can open the admin panel. The engine reads new commands every second and handles each one once.
Until then the admin panel shows the command as requested, not as done (T18).

| Column | Meaning |
|---|---|
| `command` | `pause`, `resume` or `emergency_stop`. |
| `requested_by` | The admin's email. |
| `status` | `requested` → `done` or `refused`. Only the engine changes it. |
| `result` | What the engine did, in words. |
| `requested_at`, `handled_at` | When. |

### `engine_state` — written by the engine, one row per account

| Column | Meaning |
|---|---|
| `status` | `running`, `paused` or `stopped` (a clean stop; a paused engine stays `paused`). The admin panel shows `offline` itself when `heartbeat_at` is old. |
| `hold_reason`, `hold_message` | Why no new cycle starts, as a code and in words, until a person allows it. |
| `heartbeat_at` | Updated every pass, about every second (at least every 5 s). Older than 30 s: the admin panel shows `offline` and warns (T17). |
| `book_at`, `candles_at` | When the newest order book and candles arrived. |
| `exchange_ok` | 0 while market data is failing. |
| `equity_peak` | Highest equity so far: drawdown is measured from it. |
| `drawdown_base` | After a person lifts the 30% block, drawdown alerts count from equity at that moment. |
| `drawdown_alerted` | The highest drawdown alert already sent. |
| `max_drawdown` | The account's largest drawdown so far (see "Drawdown"). |
| `close_pending` | 1 while a sale that must happen (emergency stop, stop-loss, liquidation) has not been possible yet; the engine keeps trying. |
| `closing_reason`, `closing_price` | That sale: `emergency_stop`, `stop_loss` or `liquidation`, and the price that was reached (none for an emergency stop). Kept over a restart. |
| `processed_until` | Live: the last moment market data was handled. A restart or exchange failure longer than 2 minutes after it is caught up first (see "Live engine"). |

### `candles` — written by the engine

1-minute candles in live mode (and a 1-hour candle where a funding price after a long downtime needed one), 15-minute
candles in Replay. Unique per account, interval and `open_time`.
`open`, `high`, `low`, `close`, `volume` as the exchange sent them.

### `cycles` — written by the engine

A cycle starts with a market buy and ends when the whole position is closed.

| Column | Meaning |
|---|---|
| `number` | 1, 2, 3 … per account. |
| `status`, `close_reason` | `open` or `closed`; closed by `take_profit`, `stop_loss`, `emergency_stop` or `liquidation`. |
| `started_at`, `ended_at` | When. |
| `capital_at_start`, `grid_size` | Cash when the cycle started (no position is open then), and the grid built from it. |
| `params` | Copy of the settings used by this cycle, numbers as strings. |
| `rules` | The exchange's order rules the cycle was built with: size decimals, price significant figures, price decimals, smallest order, maintenance margin rate. |
| `entry_price` | P: the average fill price of order 0. |
| `filled_levels` | How many grid orders have filled, order 0 included. |
| `position_size`, `position_cost` | HYPE bought and USDC paid, without fees. |
| `average_price` | `position_cost / position_size`, truncated to 18 decimals. |
| `take_profit_price`, `liquidation_price`, `stop_price` | Current levels, rounded as above; liquidation empty when there is none. |
| `fees`, `funding` | Paid in this cycle (funding: + received, − paid). |
| `result` | When closed: sale − cost − fees + funding. |
| `max_drawdown` | The largest open loss during the cycle, USDC (see "Drawdown"). |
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
| `price`, `size`, `notional` | As in "Market orders" and "Limit orders" above. |
| `liquidity`, `fee_rate`, `fee` | `taker` for market orders, `maker` for grid limit orders; fee = notional × rate. |
| `filled_at` | When. |
| `trigger` | What filled it: `book`, `candle_1m` or `replay_candle`. |
| `source` | The data the fill was calculated from, so `paper:verify` can calculate it again: the book levels used and their time; or the candle; and in Replay the slippage and the rule applied. |

### `funding_payments` — written by the engine

One row per hour with an open position (unique per account and hour): `rate`, `price`, `price_source`,
`position_size` and `amount`, as in "Funding" above.

### `ledger_entries` — written by the engine

Every change of the account's cash: `fee`, `funding`, `trade_result` (sale − cost when a cycle closes).
`reference` names what caused it and is unique per account, so nothing is booked twice.
`balance_after` = start capital + all entries so far.
Equity = start capital + closed results − fees ± funding + open result of the current position.

### `decisions` — written by the engine

The journal: every decision with its reason in words, including refusals
("cycle not started: first order below minimum …"). `details` holds the numbers.

### `events` — written by the engine, marked by the admin panel

Things the owner should hear about. The admin panel turns live-account events into notifications and sets
`notified_at`; Replay events are never sent. The live engine also writes `downtime` (T06), `engine_error`
(a pass was rolled back), `second_copy` (T04) and `cycle_refused`: once per new reason when no cycle starts because
of the settings, the capital or the exchange's terms (T13, T21), which do not pass by themselves.

### `equity_points` — written by the engine

Equity and drawdown over time, for the chart: once a minute live, at the close of every candle in Replay.
`price` is the price the open position was valued at (in Replay the candle close, live the best bid); `equity` = cash + position
size × `price` − position cost; `drawdown` = (highest equity so far, start capital included − equity) ÷ that
highest equity, truncated to 18 decimals.

### `telegram_messages` — written by the admin panel

Every notification and its delivery. The engine never reads or writes it and knows nothing about Telegram, so
trading goes on when Telegram or the admin panel is down (T16).

| Column | Meaning |
|---|---|
| `event_id` | The event it came from; empty for the admin panel's own messages. |
| `kind` | The event type, or `engine_offline`, `engine_back`, `data_stale`, `data_fresh`, `daily_report`. |
| `text` | The message, HTML for Telegram. |
| `driver` | `log` (only written to the log and shown on the Notifications page) or `bot` (sent to `TELEGRAM_CHAT_ID`). |
| `status`, `error` | `queued` → `sent`; `retrying` while Telegram does not answer (tried again for 24 hours); `failed` when Telegram refuses the message or the bot settings are missing. |
| `created_at`, `sent_at` | When. |

Scheduled in `admin/routes/console.php`, run by the `scheduler` container, sent by the `queue` container:

- `notifications:send`, every 5 s: every live event with an empty `notified_at` becomes one message; the event is
  marked in the same transaction. Events written while the admin panel was down are sent when it is back.
- `engine:watch`, every 10 s: one message when the live heartbeat is older than 30 s (T17) and one when it is back;
  one when the exchange answers but the order book or candles are older than 60 s, and one when they are fresh again.
- `report:daily`, 00:05 UTC: the past UTC day and the totals of the live account. The closed result is always
  given with the largest drawdown and the longest cycle.

### `verification_runs` — written by the admin panel

One row per `paper:verify` run and account: when it ran, how many cycles, fills, funding payments and equity
points it calculated again, and every problem it found, in words, with the fill, payment or cycle number.

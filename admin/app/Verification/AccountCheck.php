<?php

namespace App\Verification;

use BcMath\Number;
use Carbon\CarbonImmutable;
use Illuminate\Support\Facades\DB;
use RoundingMode;
use RuntimeException;
use stdClass;

/**
 * Calculates one account again from the data the engine stored, without using the engine's totals,
 * and lists every difference. The rules are in docs/contract.md.
 *
 * The check walks the ledger in order: every fill and every funding payment moves the cash once,
 * so walking it visits each of them with the cash the account had at that moment.
 * Then it checks each cycle's totals and every equity point.
 *
 * All arithmetic is exact (BcMath\Number). Where the contract rounds, this code rounds the same way.
 */
final class AccountCheck
{
    /** @var list<string> */
    public array $problems = [];

    public int $cyclesChecked = 0;

    public int $fillsChecked = 0;

    public int $fundingChecked = 0;

    public int $equityPointsChecked = 0;

    private Number $startCapital;

    private Number $cash;

    /** @var array<int, stdClass> cycles by id */
    private array $cycles = [];

    /** @var array<int, list<stdClass>> orders by cycle id */
    private array $orders = [];

    /** @var array<int, stdClass> */
    private array $ordersById = [];

    /** @var array<int, stdClass> fills by id */
    private array $fills = [];

    /** @var array<int, stdClass> funding payments by id */
    private array $payments = [];

    /** @var list<stdClass> candles in time order (Replay: the data set) */
    private array $candles = [];

    /** @var array<string, stdClass> the same candles by open time */
    private array $candlesByOpenTime = [];

    /** @var array<string, stdClass> and by close time */
    private array $candlesByCloseTime = [];

    /** @var array<int, Position> what each cycle holds, built up while walking the ledger */
    private array $positions = [];

    public function __construct(public readonly string $account) {}

    public function run(): void
    {
        $this->load();
        $this->cash = $this->startCapital;
        $this->walkLedger();
        foreach ($this->cycles as $cycle) {
            $this->checkCycle($cycle);
        }
        $this->checkEquityPoints();
        if ($this->candles !== [] && $this->candles[0]->interval === '15m') {
            $this->walkReplayCandles();
        }
        $this->checkMissingFunding();
    }

    // Loading

    private function load(): void
    {
        $start = DB::table('accounts')->where('code', $this->account)->value('start_capital');
        $this->startCapital = $this->number($start);

        foreach ($this->rows('cycles') as $cycle) {
            $cycle->params = json_decode($cycle->params, true);
            $cycle->rules = $cycle->rules === null ? null : json_decode($cycle->rules, true);
            $this->cycles[$cycle->id] = $cycle;
            $this->orders[$cycle->id] = [];
            $this->positions[$cycle->id] = new Position;
        }
        foreach ($this->rows('orders') as $order) {
            $this->orders[$order->cycle_id][] = $order;
            $this->ordersById[$order->id] = $order;
        }
        foreach ($this->rows('fills') as $fill) {
            $fill->source = json_decode($fill->source, true);
            $this->fills[$fill->id] = $fill;
        }
        foreach ($this->rows('funding_payments') as $payment) {
            $this->payments[$payment->id] = $payment;
        }
        $candles = DB::table('candles')->where('account', $this->account)->orderBy('open_time')->get()->all();
        foreach ($candles as $candle) {
            $this->candles[] = $candle;
            $this->candlesByOpenTime[$candle->open_time] = $candle;
            $this->candlesByCloseTime[$candle->close_time] = $candle;
        }
    }

    /** @return list<stdClass> */
    private function rows(string $table): array
    {
        return array_values(DB::table($table)->where('account', $this->account)->orderBy('id')->get()->all());
    }

    // The ledger

    private function walkLedger(): void
    {
        $seenFills = [];
        $seenPayments = [];
        foreach ($this->rows('ledger_entries') as $entry) {
            $before = $this->cash;
            $amount = $this->number($entry->amount);
            $this->cash = $before + $amount;
            $this->same("ledger entry {$entry->id}", 'balance after', $entry->balance_after, $this->cash);

            [$kind, $id] = $this->reference($entry->reference);
            if ($entry->kind === 'fee' && $kind === 'fill' && isset($this->fills[$id])) {
                $fill = $this->fills[$id];
                $seenFills[$id] = true;
                $this->checkFill($fill, $before);
                $this->same("ledger entry {$entry->id}", 'fee of fill '.$id, $amount, -$this->number($fill->fee));
            } elseif ($entry->kind === 'funding' && $kind === 'funding' && isset($this->payments[$id])) {
                $seenPayments[$id] = true;
                $this->checkFunding($this->payments[$id]);
                $this->same("ledger entry {$entry->id}", 'funding', $amount, $this->payments[$id]->amount);
            } elseif ($entry->kind === 'trade_result' && $kind === 'cycle' && isset($this->cycles[$id])) {
                $position = $this->positions[$id];
                $expected = $position->saleNotional - $position->cost;
                $this->same("ledger entry {$entry->id}", 'sale minus cost of cycle '.$this->cycles[$id]->number, $amount, $expected);
            } else {
                $this->problem("ledger entry {$entry->id}: unknown kind or reference {$entry->kind} {$entry->reference}");
            }
        }
        foreach (array_diff_key($this->fills, $seenFills) as $id => $fill) {
            $this->problem("fill {$id}: its fee is not in the ledger");
        }
        foreach (array_diff_key($this->payments, $seenPayments) as $id => $payment) {
            $this->problem("funding payment {$id}: not in the ledger");
        }
    }

    /** @return array{string, int} "fill:12:fee" → ["fill", 12] */
    private function reference(string $reference): array
    {
        $parts = explode(':', $reference);

        return [$parts[0], (int) ($parts[1] ?? 0)];
    }

    // Fills

    private function checkFill(stdClass $fill, Number $cashBefore): void
    {
        $this->fillsChecked++;
        $cycle = $this->cycles[$fill->cycle_id];
        $order = $this->ordersById[$fill->order_id] ?? null;
        $name = $this->fillName($fill, $cycle);
        if ($order === null || $order->cycle_id !== $fill->cycle_id) {
            $this->problem("{$name}: its order {$fill->order_id} is not an order of this cycle");

            return;
        }
        if ($fill->level === 0) {
            $this->checkEntry($fill, $cycle, $cashBefore, $name);
        } elseif ($fill->level !== null) {
            $this->checkGridFill($fill, $order, $name);
        } else {
            $this->checkSale($fill, $order, $cycle, $cashBefore, $name);
        }
        // Fee = notional × fee rate, exact (taker for market orders, maker for grid orders).
        $market = $fill->level === 0 || $fill->level === null;
        $rate = $cycle->params[$market ? 'taker_fee' : 'maker_fee'];
        $this->same($name, 'liquidity', $fill->liquidity, $market ? 'taker' : 'maker');
        $this->same($name, 'fee rate', $fill->fee_rate, $rate);
        $this->same($name, 'fee', $fill->fee, $this->number($fill->notional) * $this->number($rate));
        $this->same($name, 'order size', $order->size, $fill->size);

        $position = $this->positions[$cycle->id];
        $fee = $this->number($fill->fee);
        if ($fill->side === 'buy') {
            $position->buy($this->number($fill->size), $this->number($fill->notional), $fee, $fill->filled_at);
        } else {
            $position->sell($this->number($fill->notional), $fee, $fill->filled_at);
        }
    }

    /** Order 0: the market buy that starts a cycle. Its price is P, the grid is built from it. */
    private function checkEntry(stdClass $fill, stdClass $cycle, Number $cash, string $name): void
    {
        $params = $cycle->params;
        $rules = $cycle->rules;
        if ($rules === null) {
            $this->problem("cycle {$cycle->number}: the exchange rules are missing");

            return;
        }
        // Grid size = capital at the start × deposit fraction × leverage, rounded down to 8 decimals.
        $this->same("cycle {$cycle->number}", 'capital at start', $cycle->capital_at_start, $cash);
        $grid = ($cash * $this->number($params['deposit_fraction']) * new Number($params['leverage']))
            ->round(8, RoundingMode::NegativeInfinity);
        $this->same("cycle {$cycle->number}", 'grid size', $cycle->grid_size, $grid);
        $this->same("cycle {$cycle->number}", 'start time', $cycle->started_at, $fill->filled_at);

        $sizeDecimals = (int) $rules['size_decimals'];
        $weights = $this->weightsTotal($params);
        // Order 0's share of the grid: grid size × 1 / (m^0 + … + m^(n−1)).
        if ($fill->trigger === 'book') {
            $this->checkBookBuy($fill, $grid, $weights, $sizeDecimals, $name);
        } elseif ($fill->trigger === 'replay_candle') {
            $candle = $this->checkSourceCandle($fill, $name, $fill->filled_at, 'open_time');
            $slippage = $this->number($params['replay_slippage']);
            $this->same($name, 'slippage', $fill->source['slippage'] ?? '', $slippage);
            if ($candle !== null) {
                // Open plus slippage, rounded up to 8 decimals; size = share ÷ price, rounded down to the size step.
                $price = ($this->number($candle->open) * (1 + $slippage))->round(8, RoundingMode::PositiveInfinity);
                $this->same($name, 'price', $fill->price, $price);
                $this->same($name, 'size', $fill->size, $grid->div($weights * $price, $sizeDecimals));
                $this->same($name, 'notional', $fill->notional, $price * $this->number($fill->size));
            }
        } else {
            $this->problem("{$name}: unknown trigger {$fill->trigger}");
        }
        $this->same("cycle {$cycle->number}", 'entry price P', $cycle->entry_price, $fill->price);
        $this->checkGridOrders($cycle, $this->number($fill->price), $grid, $weights);
    }

    /** Live order 0: the asks from the best price up, each taken whole or as far as the budget goes. */
    private function checkBookBuy(stdClass $fill, Number $grid, Number $weights, int $sizeDecimals, string $name): void
    {
        $spentTimesWeights = new Number(0);
        $size = new Number(0);
        $notional = new Number(0);
        foreach ($fill->source['levels'] ?? [] as $level) {
            $price = $this->number($level['price']);
            // What the rest of the budget buys at this price: (grid − spent × weights) ÷ (price × weights).
            $affordable = ($grid - $spentTimesWeights)->div($price * $weights, $sizeDecimals);
            $take = min($this->number($level['size']), $affordable);
            if ($take > 0) {
                $size += $take;
                $notional += $price * $take;
                $spentTimesWeights += $price * $take * $weights;
            }
            if ($take < $this->number($level['size'])) {
                break;
            }
        }
        $this->same($name, 'size', $fill->size, $size);
        $this->same($name, 'notional', $fill->notional, $notional);
        $this->checkAveragePrice($fill, $name, $notional, $size);
    }

    /** Every limit order of the grid: price by the formula, size by its share. */
    private function checkGridOrders(stdClass $cycle, Number $entry, Number $grid, Number $weights): void
    {
        $params = $cycle->params;
        $rules = $cycle->rules;
        $orderCount = (int) $params['order_count'];
        $multiplier = 1 + $this->number($params['martingale']);
        $byLevel = [];
        foreach ($this->orders[$cycle->id] as $order) {
            if ($order->level !== null && $order->level > 0) {
                $byLevel[$order->level] = $order;
            }
        }
        for ($level = 1; $level < $orderCount; $level++) {
            $name = "cycle {$cycle->number}, grid order ".($level + 1);
            $price = $this->gridPrice($entry, $level, $params, $rules);
            // Size = grid size × m^i ÷ (m^0 + … + m^(n−1)) ÷ price, rounded down to the size step.
            $size = ($grid * $multiplier->pow($level))->div($weights * $price, (int) $rules['size_decimals']);
            $order = $byLevel[$level] ?? null;
            if ($size == 0) {
                if ($order !== null) {
                    $this->problem("{$name}: exists, but its share buys less than the smallest size step");
                }

                continue;
            }
            if ($order === null) {
                $this->problem("{$name}: missing");

                continue;
            }
            $this->same($name, 'price', $order->price, $price);
            $this->same($name, 'size', $order->size, $size);
        }
    }

    /**
     * The highest valid exchange price at or below P × (1 − overlap × (i / (n − 1))^density).
     * Checked without powers of a fraction: with density = a / b, a price p is at or below the formula exactly when
     * (P − p)^b × (n − 1)^a ≥ (overlap × P)^b × i^a.
     */
    /**
     * @param  array<string, mixed>  $params
     * @param  array<string, mixed>  $rules
     */
    private function gridPrice(Number $entry, int $level, array $params, array $rules): Number
    {
        [$a, $b] = $this->fraction($this->number($params['density']));
        $overlap = $this->number($params['grid_overlap']);
        $last = (int) $params['order_count'] - 1;
        $right = ($overlap * $entry)->pow($b) * (new Number($level))->pow($a);
        $passes = fn (Number $p): bool => $p < $entry && ($entry - $p)->pow($b) * (new Number($last))->pow($a) >= $right;

        // Start near the formula (an ordinary float), then let the exact check settle it either way.
        $estimate = (float) (string) $entry * (1 - (float) (string) $overlap * ($level / $last) ** ($a / $b));
        $price = $this->validPriceBelow(new Number(sprintf('%.10F', $estimate)), $rules);
        while (! $passes($price)) {
            $price = $this->previousValidPrice($price, $rules);
        }
        while ($passes($this->nextValidPrice($price, $rules))) {
            $price = $this->nextValidPrice($price, $rules);
        }

        return $price;
    }

    private function checkGridFill(stdClass $fill, stdClass $order, string $name): void
    {
        // A grid order fills at its own price: notional = price × size.
        $this->same($name, 'price', $fill->price, $order->price);
        $this->same($name, 'notional', $fill->notional, $this->number($order->price) * $this->number($fill->size));
        $this->same($name, 'order status', $order->status, 'filled');
        $price = $this->number($order->price);
        $source = $fill->source;
        if ($fill->trigger === 'book') {
            // The best ask was below the order price.
            if (! ($this->number($source['best_ask']['price'] ?? '0') < $price)) {
                $this->problem("{$name}: the best ask {$this->show($source['best_ask']['price'] ?? '?')} is not below the order price");
            }
        } elseif ($fill->trigger === 'candle_1m') {
            // A 1-minute low below the order price, in a candle that started after the minute the order was placed.
            $placedMinute = CarbonImmutable::parse($order->placed_at, 'UTC')->startOfMinute();
            $candleStart = CarbonImmutable::parse($source['candle']['open_time'] ?? '', 'UTC');
            if ($candleStart < $placedMinute->addMinute()) {
                $this->problem("{$name}: the candle of {$candleStart->format('H:i')} UTC started before the order existed");
            }
            if (! ($this->number($source['candle']['low'] ?? '0') < $price)) {
                $this->problem("{$name}: the candle low is not below the order price");
            }
        } elseif ($fill->trigger === 'replay_candle') {
            $candle = $this->checkSourceCandle($fill, $name, $fill->filled_at, 'close_time');
            if ($candle !== null && ! ($this->number($candle->low) < $price)) {
                $this->problem("{$name}: the candle low {$this->show($candle->low)} is not below the order price");
            }
        } else {
            $this->problem("{$name}: unknown trigger {$fill->trigger}");
        }
    }

    /** The sale that closes a cycle: take-profit, stop-loss or liquidation. */
    private function checkSale(stdClass $fill, stdClass $order, stdClass $cycle, Number $cash, string $name): void
    {
        $position = $this->positions[$cycle->id];
        $this->same($name, 'size (the whole position)', $fill->size, $position->size);
        $this->same($name, 'reason', $order->purpose, $cycle->close_reason);
        $takeProfit = $this->takeProfitPrice($position, $cycle);
        if ($fill->trigger === 'book') {
            // The bids from the best price down until the whole position is sold.
            $left = $this->number($fill->size);
            $notional = new Number(0);
            foreach ($fill->source['levels'] ?? [] as $level) {
                $part = min($this->number($level['size']), $left);
                $notional += $this->number($level['price']) * $part;
                $left -= $part;
                if ($left == 0) {
                    break;
                }
            }
            $this->same($name, 'notional', $fill->notional, $notional);
            $this->checkAveragePrice($fill, $name, $notional, $this->number($fill->size));
            if ($order->purpose === 'take_profit' && $this->number($fill->price) < $takeProfit) {
                $this->problem("{$name}: sold at {$this->show($fill->price)}, below take-profit {$this->show($takeProfit)}");
            }

            return;
        }
        if ($fill->trigger !== 'replay_candle') {
            $this->problem("{$name}: unknown trigger {$fill->trigger}");

            return;
        }
        $candle = $this->checkSourceCandle($fill, $name, $fill->filled_at, 'close_time');
        if ($candle === null) {
            return;
        }
        $slippage = $this->number($cycle->params['replay_slippage']);
        if ($order->purpose === 'take_profit') {
            // At the take-profit price, when the high minus slippage reached it.
            $this->same($name, 'price', $fill->price, $takeProfit);
            if ($this->number($candle->high) * (1 - $slippage) < $takeProfit) {
                $this->problem("{$name}: the candle high minus slippage does not reach take-profit {$this->show($takeProfit)}");
            }
        } else {
            // Stop-loss or liquidation: at the trigger, or at the open if the candle opened below it, minus slippage.
            $trigger = $order->purpose === 'stop_loss'
                ? $this->stopPrice($cycle)
                : $this->liquidationPrice($position, $cash, $cycle);
            $this->same($name, 'trigger price', $fill->source['trigger_price'] ?? '', $trigger ?? '');
            if ($trigger === null) {
                return;
            }
            if ($this->number($candle->low) > $trigger) {
                $this->problem("{$name}: the candle low {$this->show($candle->low)} did not reach {$this->show($trigger)}");
            }
            $price = (min($trigger, $this->number($candle->open)) * (1 - $slippage))->round(8, RoundingMode::NegativeInfinity);
            $this->same($name, 'price', $fill->price, $price);
        }
        $this->same($name, 'notional', $fill->notional, $this->number($fill->price) * $this->number($fill->size));
    }

    /** Fill price = notional ÷ size, truncated to 18 decimals, from the calculated notional and size. */
    private function checkAveragePrice(stdClass $fill, string $name, Number $notional, Number $size): void
    {
        if ($size == 0) {
            $this->problem("{$name}: size is zero");

            return;
        }
        $this->same($name, 'price', $fill->price, $notional->div($size, 18));
    }

    /** Replay: the candle in the fill's source is the stored candle, and the fill has the candle's time. */
    private function checkSourceCandle(stdClass $fill, string $name, string $filledAt, string $timeColumn): ?stdClass
    {
        $source = $fill->source['candle'] ?? [];
        $openTime = CarbonImmutable::parse($source['open_time'] ?? '', 'UTC')->format('Y-m-d H:i:s.v');
        $candle = $this->candlesByOpenTime[$openTime] ?? null;
        if ($candle === null) {
            $this->problem("{$name}: no stored candle at {$openTime} UTC");

            return null;
        }
        foreach (['open', 'high', 'low', 'close'] as $price) {
            $this->same($name, "candle {$price}", $source[$price] ?? '', $candle->{$price});
        }
        $this->same($name, 'time', $filledAt, $candle->{$timeColumn});

        return $candle;
    }

    // Funding

    private function checkFunding(stdClass $payment): void
    {
        $this->fundingChecked++;
        $cycle = $this->cycles[$payment->cycle_id];
        $name = "funding payment {$payment->id} (cycle {$cycle->number}, {$payment->funding_time} UTC)";
        // The position held at the funding time: the cycle's buys filled at or before it.
        $size = new Number(0);
        foreach ($this->fills as $fill) {
            if ($fill->cycle_id === $cycle->id && $fill->side === 'buy' && $fill->filled_at <= $payment->funding_time) {
                $size += $this->number($fill->size);
            }
        }
        $sale = $this->positions[$cycle->id]->closedAt;
        if ($size == 0 || ($sale !== null && $sale < $payment->funding_time)) {
            $this->problem("{$name}: no position was open at that time");
        }
        $this->same($name, 'position size', $payment->position_size, $size);
        // Amount = −(size × price × rate), truncated toward zero to 18 decimals.
        $amount = -($size * $this->number($payment->price) * $this->number($payment->rate))->round(18, RoundingMode::TowardsZero);
        $this->same($name, 'amount', $payment->amount, $amount);
        $this->checkFundingPrice($payment, $name);
    }

    /** Without an oracle price: the close of the last candle that ended before the funding time. */
    private function checkFundingPrice(stdClass $payment, string $name): void
    {
        if ($payment->price_source === 'oracle') {
            return; // The oracle price was read live; there is nothing stored to calculate it from.
        }
        $previous = null;
        $current = null;
        foreach ($this->candles as $candle) {
            if ($candle->close_time < $payment->funding_time) {
                $previous = $candle;
            } elseif ($candle->open_time <= $payment->funding_time) {
                $current = $candle;
                break;
            }
        }
        if ($payment->price_source === 'candle_close' && $previous !== null) {
            $this->same($name, 'price (close of the previous candle)', $payment->price, $previous->close);
        } elseif ($payment->price_source === 'candle_open' && $previous === null && $current !== null) {
            $this->same($name, 'price (open of the first candle)', $payment->price, $current->open);
        } else {
            $this->problem("{$name}: price source {$payment->price_source} does not fit the stored candles");
        }
    }

    // Cycles

    private function checkCycle(stdClass $cycle): void
    {
        $this->cyclesChecked++;
        $name = "cycle {$cycle->number}";
        $position = $this->positions[$cycle->id];
        if ($position->size == 0) {
            $this->problem("{$name}: has no fills");

            return;
        }
        $this->same($name, 'position size', $cycle->position_size, $position->size);
        $this->same($name, 'position cost', $cycle->position_cost, $position->cost);
        $this->same($name, 'filled orders', $cycle->filled_levels, $position->buys);
        $this->same($name, 'average price', $cycle->average_price, $position->cost->div($position->size, 18));
        $this->same($name, 'take-profit price', $cycle->take_profit_price, $this->takeProfitPrice($position, $cycle));
        $this->same($name, 'stop price', $cycle->stop_price ?? '', $this->stopPrice($cycle) ?? '');
        $this->same($name, 'fees', $cycle->fees, $position->fees);
        $this->same($name, 'funding', $cycle->funding, $this->fundingOf($cycle));

        $open = array_filter($this->orders[$cycle->id], fn (stdClass $order): bool => $order->type === 'limit' && $order->status !== 'filled');
        if ($position->closedAt === null) {
            $this->same($name, 'status', $cycle->status, 'open');
            $this->same($name, 'liquidation price', $cycle->liquidation_price ?? '', $this->liquidationPrice($position, $this->cash, $cycle) ?? '');
            foreach ($open as $order) {
                $this->same("{$name}, grid order ".($order->level + 1), 'status', $order->status, 'open');
            }
        } else {
            // Result = sale − cost − fees + funding.
            $result = $position->saleNotional - $position->cost - $position->fees + $this->fundingOf($cycle);
            $this->same($name, 'status', $cycle->status, 'closed');
            $this->same($name, 'end time', $cycle->ended_at ?? '', $position->closedAt);
            $this->same($name, 'result', $cycle->result ?? '', $result);
            foreach ($open as $order) {
                $this->same("{$name}, grid order ".($order->level + 1), 'status', $order->status, 'cancelled');
            }
        }
        $gridOrders = array_filter($this->orders[$cycle->id], fn (stdClass $order): bool => $order->type === 'limit');
        $exhausted = $open === [] && $gridOrders !== [] ? $position->lastGridFillAt : null;
        $this->same($name, 'grid exhausted at', $cycle->grid_exhausted_at ?? '', $exhausted ?? '');
    }

    private function fundingOf(stdClass $cycle): Number
    {
        $total = new Number(0);
        foreach ($this->payments as $payment) {
            if ($payment->cycle_id === $cycle->id) {
                $total += $this->number($payment->amount);
            }
        }

        return $total;
    }

    /** Average entry price × (1 + take_profit), rounded up to 8 decimals. */
    private function takeProfitPrice(Position $position, stdClass $cycle): Number
    {
        return $this->divideUp($position->cost * (1 + $this->number($cycle->params['take_profit'])), $position->size, 8);
    }

    /** P × (1 − stop_loss), rounded down to 8 decimals; none without a stop-loss. */
    private function stopPrice(stdClass $cycle): ?Number
    {
        $stopLoss = $cycle->params['stop_loss'] ?? null;
        if ($stopLoss === null) {
            return null;
        }

        return ($this->number($cycle->entry_price) * (1 - $this->number($stopLoss)))->round(8, RoundingMode::NegativeInfinity);
    }

    /** (position cost − cash) ÷ (position size × (1 − maintenance margin)), rounded up; none when not above zero. */
    private function liquidationPrice(Position $position, Number $cash, stdClass $cycle): ?Number
    {
        $margin = $this->number($cycle->rules['maintenance_margin_rate'] ?? '0');
        if ($position->size == 0 || $position->cost - $cash <= 0) {
            return null;
        }

        return $this->divideUp($position->cost - $cash, $position->size * (1 - $margin), 8);
    }

    // Equity points

    /** Equity = cash + size × price − cost at that moment; drawdown from the highest equity so far. */
    private function checkEquityPoints(): void
    {
        $ledger = $this->rows('ledger_entries');
        $fills = array_values($this->fills);
        $cash = $this->startCapital;
        $size = new Number(0);
        $cost = new Number(0);
        $peak = $this->startCapital;
        $l = 0;
        $f = 0;
        $points = DB::table('equity_points')->where('account', $this->account)->orderBy('at')->get()->all();
        foreach ($points as $point) {
            $this->equityPointsChecked++;
            $name = "equity point at {$point->at} UTC";
            while ($l < count($ledger) && $ledger[$l]->occurred_at <= $point->at) {
                $cash = $this->number($ledger[$l++]->balance_after);
            }
            while ($f < count($fills) && $fills[$f]->filled_at <= $point->at) {
                $fill = $fills[$f++];
                if ($fill->side === 'buy') {
                    $size += $this->number($fill->size);
                    $cost += $this->number($fill->notional);
                } else {
                    $size = new Number(0);
                    $cost = new Number(0);
                }
            }
            if ($point->price === null) {
                $this->problem("{$name}: the price is missing");

                continue;
            }
            $equity = $cash + $size * $this->number($point->price) - $cost;
            $this->same($name, 'equity', $point->equity, $equity);
            $peak = max($peak, $equity);
            $this->same($name, 'drawdown', $point->drawdown, ($peak - $equity)->div($peak, 18));
            // Replay values the position at the candle close. Live uses the best bid of that moment: the order book
            // is not stored, so only the arithmetic above can be checked (like an oracle funding price).
            if ($this->candles !== [] && $this->candles[0]->interval === '15m') {
                $candle = $this->candlesByCloseTime[$point->at] ?? null;
                $this->same($name, 'price (candle close)', $point->price, $candle->close ?? '');
            }
        }
    }

    // What is missing (Replay)

    /**
     * Walks the candles the way Replay does (open, then low, then high) and looks for what did not happen
     * but should have: a cycle that could start, a grid order the low went through, a stop, liquidation or
     * take-profit the price reached. On the way it calculates each cycle's largest open loss and the
     * account's largest drawdown (docs/contract.md, "Drawdown").
     */
    private function walkReplayCandles(): void
    {
        $cycles = array_values($this->cycles);
        $ledger = $this->rows('ledger_entries');
        $refusals = array_values(DB::table('decisions')->where('account', $this->account)
            ->where('action', 'cycle_not_started')->orderBy('decided_at')->pluck('decided_at')
            ->map(fn (mixed $time): string => (string) $time)->all());
        $cash = $this->startCapital;
        $peak = $this->startCapital;
        $worst = new Number(0);
        $largestLoss = [];
        $hold = false;
        $params = null;
        $next = 0;
        $current = null;
        $lastStart = null;
        $l = 0;

        foreach ($this->candles as $candle) {
            $at = "the candle at {$candle->open_time} UTC";
            // Open: the cycle that closed in an earlier candle is over; a new one starts at the open, if it may.
            if ($current !== null && $this->positions[$current->id]->closedAt !== null
                && $this->positions[$current->id]->closedAt < $candle->open_time) {
                $current = null;
            }
            $started = false;
            if ($current === null) {
                $cycle = $cycles[$next] ?? null;
                if ($cycle !== null && $cycle->started_at === $candle->open_time) {
                    if ($hold) {
                        $this->problem("cycle {$cycle->number}: started at {$at} while waiting for a person");
                    }
                    $current = $cycle;
                    $params = $cycle->params;
                    $lastStart = $candle->open_time;
                    $started = true;
                    $next++;
                } elseif (! $hold && ! $this->refusedSince($refusals, $lastStart, $candle->open_time)) {
                    $this->problem("{$at}: no cycle was open and none started, and no reason was written");
                }
            }

            // The cash up to this candle's close; before the sale, if the cycle was sold in this candle.
            $cashBeforeSale = null;
            while ($l < count($ledger) && $ledger[$l]->occurred_at <= $candle->close_time) {
                if ($cashBeforeSale === null && $this->isSale($ledger[$l])) {
                    $cashBeforeSale = $cash;
                }
                $cash = $this->number($ledger[$l++]->balance_after);
            }

            $size = new Number(0);
            $cost = new Number(0);
            $closedHere = false;
            if ($current !== null) {
                [$size, $cost, $held, $closedHere] = $this->replayCandle($current, $candle, $started, $cashBeforeSale ?? $cash, $at);
                $loss = $cost - $size * $held;
                $largestLoss[$current->id] = max($largestLoss[$current->id] ?? new Number(0), $loss);
                // Drawdown at that price, against the highest equity before this candle.
                $heldEquity = ($cashBeforeSale ?? $cash) + $size * $held - $cost;
                $worst = max($worst, ($peak - $heldEquity)->div($peak, 18));
                if ($closedHere) {
                    $hold = $hold || in_array($current->close_reason, ['stop_loss', 'liquidation'], true);
                    $size = new Number(0);
                    $cost = new Number(0);
                }
            }
            // Close: the equity point; only then may the highest equity rise.
            $equity = $cash + $size * $this->number($candle->close) - $cost;
            $worst = max($worst, ($peak - $equity)->div($peak, 18));
            $peak = max($peak, $equity);
            if ($params !== null && $worst >= $this->number($params['drawdown_block'])) {
                $hold = true;
            }
        }
        if ($next < count($cycles)) {
            $this->problem("cycle {$cycles[$next]->number}: does not start at the open of a stored candle");
        }

        foreach ($this->cycles as $cycle) {
            $this->same("cycle {$cycle->number}", 'largest open loss', $cycle->max_drawdown, $largestLoss[$cycle->id] ?? new Number(0));
        }
        $stored = DB::table('engine_state')->where('account', $this->account)->value('max_drawdown');
        $this->same('the account', 'largest drawdown', $stored ?? 'missing', $worst);
    }

    /**
     * One candle of an open cycle. Returns the position after the low, the lowest price it was held at
     * (the low, or the price a stop or liquidation sold at) and whether the cycle closed in this candle.
     *
     * @return array{Number, Number, Number, bool}
     */
    private function replayCandle(stdClass $cycle, stdClass $candle, bool $started, Number $cash, string $at): array
    {
        $name = "cycle {$cycle->number}";
        $low = $this->number($candle->low);
        $filledHere = false;
        $size = new Number(0);
        $cost = new Number(0);
        $sale = null;
        $fillOf = [];
        foreach ($this->fills as $fill) {
            if ($fill->cycle_id !== $cycle->id) {
                continue;
            }
            $fillOf[$fill->order_id] = $fill;
            if ($fill->side === 'sell') {
                $sale = $fill;
            } elseif ($fill->filled_at <= $candle->close_time) {
                $size += $this->number($fill->size);
                $cost += $this->number($fill->notional);
                $filledHere = $filledHere || ($fill->level !== 0 && $fill->filled_at === $candle->close_time);
            }
        }
        // Low: every grid order the low went below fills in this candle.
        foreach ($this->orders[$cycle->id] as $order) {
            $fill = $fillOf[$order->id] ?? null;
            $filledBefore = $fill !== null && $fill->filled_at < $candle->close_time;
            $filledNow = $fill !== null && $fill->filled_at === $candle->close_time;
            if ($order->type === 'limit' && ! $filledBefore && ! $filledNow && $low < $this->number($order->price)) {
                $this->problem("{$name}, grid order ".($order->level + 1).": {$at} went below its price "
                    .$this->show($order->price).', but it did not fill');
            }
        }
        $closedHere = $sale !== null && $sale->filled_at === $candle->close_time;
        $reason = $closedHere ? $cycle->close_reason : null;
        $position = new Position;
        $position->size = $size;
        $position->cost = $cost;

        // Then a stop or liquidation the low reached, the higher price first.
        $triggers = [];
        $stop = $this->stopPrice($cycle);
        $liquidation = $this->liquidationPrice($position, $cash, $cycle);
        foreach (['stop_loss' => $stop, 'liquidation' => $liquidation] as $purpose => $price) {
            if ($price !== null && $low <= $price) {
                $triggers[$purpose] = $price;
            }
        }
        if ($triggers !== []) {
            $first = array_search(max($triggers), $triggers, true);
            if ($reason !== $first) {
                $words = $first === 'stop_loss' ? 'the stop-loss' : 'the liquidation price';
                $this->problem("{$name}: {$at} reached {$words} ".$this->show(max($triggers))
                    .', but the cycle was not closed by it');
            }
        }
        $forced = $closedHere && in_array($reason, ['stop_loss', 'liquidation'], true);
        $held = $forced ? $this->number($sale->price) : $low;

        // High: take-profit, but not in a candle where the cycle started or a grid order filled.
        if (! $forced && $size > 0) {
            $takeProfit = $this->takeProfitPrice($position, $cycle);
            $reached = $this->number($candle->high) * (1 - $this->number($cycle->params['replay_slippage'])) >= $takeProfit;
            if ($reached && ! $started && ! $filledHere && $reason !== 'take_profit') {
                $this->problem("{$name}: {$at} reached take-profit {$this->show($takeProfit)}, but the cycle was not closed");
            }
            if ($reason === 'take_profit' && ($started || $filledHere)) {
                $this->problem("{$name}: closed by take-profit in {$at}, where it started or a grid order filled");
            }
        }

        return [$size, $cost, $held, $closedHere];
    }

    /** @param list<string> $refusals */
    private function refusedSince(array $refusals, ?string $lastStart, string $time): bool
    {
        foreach ($refusals as $refusal) {
            if (($lastStart === null || $refusal > $lastStart) && $refusal <= $time) {
                return true;
            }
        }

        return false;
    }

    private function isSale(stdClass $entry): bool
    {
        [$kind, $id] = $this->reference($entry->reference);

        return $kind === 'fill' && ($this->fills[$id]->side ?? null) === 'sell';
    }

    // What is missing (all accounts)

    /**
     * Every full hour with an open position has a funding payment for that cycle. The data ends at the last
     * candle's close (Replay) or the last heartbeat (live); the last 15 minutes before that are not required yet.
     */
    private function checkMissingFunding(): void
    {
        $end = $this->candles !== [] && $this->candles[0]->interval === '15m'
            ? end($this->candles)->close_time
            : DB::table('engine_state')->where('account', $this->account)->value('heartbeat_at');
        if (! is_string($end)) {
            return;
        }
        $limit = CarbonImmutable::parse($end, 'UTC')->subMinutes(15);
        $paid = [];
        foreach ($this->payments as $payment) {
            $paid[$payment->cycle_id.' '.substr($payment->funding_time, 0, 13)] = true;
        }
        foreach ($this->cycles as $cycle) {
            $closedAt = $this->positions[$cycle->id]->closedAt;
            $hour = CarbonImmutable::parse($cycle->started_at, 'UTC')->ceilHour();
            for (; $hour <= $limit; $hour = $hour->addHour()) {
                $time = $hour->format('Y-m-d H:i:s.v');
                if ($closedAt !== null && $closedAt <= $time) {
                    break;
                }
                if (! isset($paid[$cycle->id.' '.substr($time, 0, 13)])) {
                    $this->problem("cycle {$cycle->number}: no funding payment for the hour {$hour->format('Y-m-d H:i')} UTC, "
                        .'although the position was open');
                }
            }
        }
    }

    // Numbers

    /**
     * Weights total m^0 + … + m^(n−1), m = 1 + martingale: a grid order's share is m^i ÷ this.
     *
     * @param  array<string, mixed>  $params
     */
    private function weightsTotal(array $params): Number
    {
        $multiplier = 1 + $this->number($params['martingale']);
        $total = new Number(0);
        for ($i = 0; $i < (int) $params['order_count']; $i++) {
            $total += $multiplier->pow($i);
        }

        return $total;
    }

    /**
     * A decimal with at most 2 decimals as a / b in lowest terms: 1.6 → [8, 5].
     *
     * @return array{int, int}
     */
    private function fraction(Number $value): array
    {
        $a = (int) (string) ($value * 100)->round(0);
        $b = 100;
        foreach ([2, 2, 5, 5] as $prime) {
            if ($a % $prime === 0 && $b % $prime === 0) {
                $a = intdiv($a, $prime);
                $b = intdiv($b, $prime);
            }
        }

        return [$a, $b];
    }

    /**
     * Valid Hyperliquid prices: at most 5 significant figures and at most (6 − size decimals) decimals.
     * The step near a price, as a number of decimals: 99.123 → 3, 100.12 → 2, 12345 → 0.
     *
     * @param  array<string, mixed>  $rules
     */
    private function priceDecimals(Number $price, array $rules): int
    {
        $digitsBeforePoint = strlen(explode('.', (string) $price->floor())[0]);
        if ($price < 1) {
            // 0.012345: count the zeros after the point, the first significant digit comes after them.
            $fraction = explode('.', (string) $price)[1] ?? '';
            $digitsBeforePoint = -(strspn($fraction, '0'));
        }
        $decimals = (int) $rules['price_significant_figures'] - $digitsBeforePoint;

        return max(0, min($decimals, (int) $rules['price_max_decimals']));
    }

    /** @param array<string, mixed> $rules */
    private function validPriceBelow(Number $price, array $rules): Number
    {
        return $price->round($this->priceDecimals($price, $rules), RoundingMode::NegativeInfinity);
    }

    /** @param array<string, mixed> $rules */
    private function previousValidPrice(Number $price, array $rules): Number
    {
        $smallestStep = (new Number(1))->div((new Number(10))->pow((int) $rules['price_max_decimals']));

        return $this->validPriceBelow($price - $smallestStep, $rules);
    }

    /** @param array<string, mixed> $rules */
    private function nextValidPrice(Number $price, array $rules): Number
    {
        $decimals = $this->priceDecimals($price, $rules);

        return $price + (new Number(1))->div((new Number(10))->pow($decimals));
    }

    /** a ÷ b rounded up to the given decimals (a, b above zero). */
    private function divideUp(Number $a, Number $b, int $decimals): Number
    {
        $down = $a->div($b, $decimals);

        return $down * $b == $a ? $down : $down + (new Number(1))->div((new Number(10))->pow($decimals));
    }

    /** Numbers from MySQL and from the engine's JSON are text; the engine may write 1E-7 for 0.0000001. */
    private function number(mixed $value): Number
    {
        $text = is_scalar($value) || $value instanceof Number ? (string) $value : '';
        if (! is_numeric($text)) {
            throw new RuntimeException("not a number: {$text}");
        }
        if (preg_match('/^(-?[0-9.]+)[eE]([+-]?[0-9]+)$/', $text, $parts) === 1 && is_numeric($parts[1])) {
            $power = (new Number(10))->pow(abs((int) $parts[2]));

            return (int) $parts[2] >= 0 ? new Number($parts[1]) * $power : (new Number($parts[1]))->div($power, 60);
        }

        return new Number($text);
    }

    // Reporting

    private function fillName(stdClass $fill, stdClass $cycle): string
    {
        $what = match (true) {
            $fill->level === 0 => 'order 1, market',
            $fill->level !== null => 'grid order '.($fill->level + 1),
            default => 'sale',
        };

        return "fill {$fill->id} (cycle {$cycle->number}, {$what})";
    }

    /** Records a problem when the stored value differs from the calculated one. Numbers compare by value. */
    private function same(string $where, string $what, mixed $stored, mixed $calculated): void
    {
        $isNumber = fn (mixed $v): bool => $v instanceof Number || (is_string($v) && is_numeric($v)) || is_int($v);
        if ($isNumber($stored) && $isNumber($calculated)) {
            if ($this->number($stored) == $this->number($calculated)) {
                return;
            }
        } elseif ((string) $stored === (string) $calculated) {
            return;
        }
        $this->problem("{$where}: {$what} {$this->show($stored)} stored, {$this->show($calculated)} calculated");
    }

    private function show(mixed $value): string
    {
        $text = $value instanceof Number ? (string) $value : (string) $value;
        if ($text === '') {
            return 'empty';
        }
        if (is_numeric($text) && str_contains($text, '.')) {
            $text = rtrim(rtrim($text, '0'), '.');
        }

        return $text;
    }

    private function problem(string $text): void
    {
        $this->problems[] = $text;
    }
}

<?php

namespace App\Filament\Widgets;

use App\Models\Candle;
use App\Models\Cycle;
use App\Models\Order;
use App\Providers\Filament\AdminPanelProvider;
use App\Support\Num;
use Carbon\CarbonImmutable;
use Filament\Support\RawJs;
use Filament\Widgets\ChartWidget;
use Filament\Widgets\Concerns\InteractsWithPageFilters;

/**
 * The price with the grid of the current (or last) cycle: filled orders, waiting orders, average price,
 * take-profit and, when it is near, the estimated liquidation price.
 */
class PriceChart extends ChartWidget
{
    use InteractsWithPageFilters;
    use ReadsAccount;

    /** More points do not show more on a chart this wide. */
    public const MAX_POINTS = 300;

    protected static ?int $sort = 4;

    protected int|string|array $columnSpan = 'full';

    protected ?string $pollingInterval = '15s';

    protected ?string $maxHeight = '420px';

    public function getHeading(): string
    {
        $cycle = $this->cycle();

        return $cycle === null ? 'Price' : 'Price and the grid of cycle '.$cycle->number.($cycle->status === 'open' ? '' : ' (closed)');
    }

    public function getDescription(): string
    {
        return 'Candle closes, times in UTC. Thick white: price. Lilac: filled grid orders. Dashed grey: waiting orders. Solid grey: average price. Green: take-profit.';
    }

    protected function getType(): string
    {
        return 'line';
    }

    private function cycle(): ?Cycle
    {
        return Cycle::query()->where('account', $this->accountCode())->orderByDesc('number')->first();
    }

    /**
     * @return array<string, mixed>
     */
    protected function getData(): array
    {
        $account = $this->accountCode();
        $live = $account === 'live';
        $cycle = $this->cycle();
        $margin = $live ? 30 * 60 : 24 * 3600;
        $query = Candle::query()->where('account', $account)->where('interval', $live ? '1m' : '15m')->orderBy('open_time');
        if ($cycle !== null) {
            $query->where('open_time', '>=', $cycle->started_at->subSeconds($margin));
            if ($cycle->ended_at !== null) {
                $query->where('open_time', '<=', $cycle->ended_at->addSeconds($margin));
            }
        } elseif ($live) {
            $query->where('open_time', '>=', CarbonImmutable::now('UTC')->subHours(3));
        }
        $candles = $query->get(['open_time', 'close']);
        $step = max(1, (int) ceil($candles->count() / self::MAX_POINTS));
        $points = $candles->filter(fn (Candle $candle, int $i): bool => $i % $step === 0 || $i === $candles->count() - 1)->values();
        $labels = $points->map(fn (Candle $candle): string => $candle->open_time->format('M j H:i'))->all();
        $count = count($labels);
        $c = AdminPanelProvider::COLORS;

        $line = fn (string $label, string $value, string $color, bool $dashed = false, float $width = 1.5): array => [
            'label' => $label,
            'data' => array_fill(0, $count, Num::exact($value)), // Chart.js reads the exact text as a number.
            'borderColor' => $color,
            'backgroundColor' => $color,
            'borderWidth' => $width,
            'borderDash' => $dashed ? [6, 4] : [],
            'pointRadius' => 0,
            'fill' => false,
        ];

        $datasets = [[
            'label' => 'Price',
            'data' => $points->map(fn (Candle $candle): string => Num::exact($candle->close))->all(),
            // The thickest and lightest line, drawn over the grid, so it reads first.
            'borderColor' => $c['text'],
            'backgroundColor' => $c['text'],
            'borderWidth' => 3,
            'order' => -1,
            'pointRadius' => 0,
            'fill' => false,
            'tension' => 0,
        ]];

        if ($cycle !== null && $count > 0) {
            $orders = Order::query()->where('cycle_id', $cycle->id)->whereNotNull('level')->orderBy('level')->get();
            $lowest = null;
            foreach ($orders as $order) {
                $price = $order->status === 'filled' && $order->price === null ? $cycle->entry_price : $order->price;
                if ($price === null || $order->status === 'cancelled') {
                    continue;
                }
                $lowest = $price;
                $datasets[] = $order->status === 'filled'
                    ? $line('Filled grid orders', $price, $c['accent'])
                    : $line('Waiting grid orders', $price, $c['muted'].'99', dashed: true, width: 1); // 60% opaque: behind the price
            }
            if ($cycle->entry_price !== null && $orders->where('level', 0)->isEmpty()) {
                $datasets[] = $line('Filled grid orders', $cycle->entry_price, $c['accent']);
            }
            if ($cycle->average_price !== null) {
                $datasets[] = $line('Average price '.Num::price($cycle->average_price), $cycle->average_price, $c['muted'], width: 2);
            }
            if ($cycle->take_profit_price !== null) {
                $datasets[] = $line('Take-profit '.Num::price($cycle->take_profit_price), $cycle->take_profit_price, $c['success'], width: 2);
            }
            // Far below the grid it would squeeze the chart; the overview names it anyway.
            if ($cycle->liquidation_price !== null && $lowest !== null && Num::of($cycle->liquidation_price) > Num::of($lowest) * '0.7') {
                $datasets[] = $line('Estimated liquidation '.Num::price($cycle->liquidation_price), $cycle->liquidation_price, $c['danger'], dashed: true);
            }
        }

        return ['labels' => $labels, 'datasets' => $datasets];
    }

    protected function getOptions(): RawJs
    {
        $c = AdminPanelProvider::COLORS;

        return RawJs::make(<<<JS
            {
                animation: { duration: 0 },
                interaction: { mode: 'nearest', intersect: false },
                plugins: {
                    legend: {
                        labels: {
                            color: '{$c['text']}',
                            boxHeight: 2,
                            // One legend entry per kind of line, not one per grid order.
                            filter: (item, data) => data.datasets.findIndex((d) => d.label === item.text) === item.datasetIndex,
                        },
                    },
                },
                scales: {
                    x: { ticks: { color: '{$c['muted']}', maxTicksLimit: 8 }, grid: { color: '{$c['line']}' } },
                    y: { ticks: { color: '{$c['muted']}' }, grid: { color: '{$c['line']}' } },
                },
            }
        JS);
    }
}

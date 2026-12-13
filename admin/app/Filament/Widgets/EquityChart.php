<?php

namespace App\Filament\Widgets;

use App\Models\EquityPoint;
use App\Providers\Filament\AdminPanelProvider;
use App\Support\Num;
use Filament\Support\RawJs;
use Filament\Widgets\ChartWidget;
use Filament\Widgets\Concerns\InteractsWithPageFilters;

/**
 * Equity over time, with the start capital as a line to compare.
 */
class EquityChart extends ChartWidget
{
    use InteractsWithPageFilters;
    use ReadsAccount;

    protected static ?int $sort = 5;

    protected int|string|array $columnSpan = 'full';

    protected ?string $pollingInterval = '60s';

    protected ?string $maxHeight = '300px';

    protected ?string $heading = 'Equity, USDC';

    public function getDescription(): string
    {
        return 'Cash plus the open position at its price: once a minute live, at every candle close in Replay. Dashed: start capital.';
    }

    protected function getType(): string
    {
        return 'line';
    }

    /**
     * @return array<string, mixed>
     */
    protected function getData(): array
    {
        $view = $this->view();
        $points = EquityPoint::query()->where('account', $view->account->code)->orderBy('at')->get(['at', 'equity']);
        $step = max(1, (int) ceil($points->count() / PriceChart::MAX_POINTS));
        $points = $points->filter(fn (EquityPoint $p, int $i): bool => $i % $step === 0 || $i === $points->count() - 1)->values();
        $c = AdminPanelProvider::COLORS;

        return [
            'labels' => $points->map(fn (EquityPoint $p): string => $p->at->format('M j H:i'))->all(),
            'datasets' => [
                [
                    'label' => 'Equity',
                    'data' => $points->map(fn (EquityPoint $p): string => Num::exact($p->equity))->all(),
                    'borderColor' => $c['accent'],
                    'backgroundColor' => $c['accent'],
                    'borderWidth' => 2,
                    'pointRadius' => 0,
                    'fill' => false,
                ],
                [
                    'label' => 'Start capital',
                    'data' => array_fill(0, $points->count(), Num::exact($view->account->start_capital)),
                    'borderColor' => $c['muted'],
                    'backgroundColor' => $c['muted'],
                    'borderWidth' => 1,
                    'borderDash' => [6, 4],
                    'pointRadius' => 0,
                    'fill' => false,
                ],
            ],
        ];
    }

    protected function getOptions(): RawJs
    {
        $c = AdminPanelProvider::COLORS;

        return RawJs::make(<<<JS
            {
                animation: { duration: 0 },
                interaction: { mode: 'index', intersect: false },
                plugins: { legend: { labels: { color: '{$c['text']}', boxHeight: 2 } } },
                scales: {
                    x: { ticks: { color: '{$c['muted']}', maxTicksLimit: 8 }, grid: { color: '{$c['line']}' } },
                    y: { ticks: { color: '{$c['muted']}' }, grid: { color: '{$c['line']}' } },
                },
            }
        JS);
    }
}

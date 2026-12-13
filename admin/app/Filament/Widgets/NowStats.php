<?php

namespace App\Filament\Widgets;

use App\Support\Num;
use Filament\Widgets\Concerns\InteractsWithPageFilters;
use Filament\Widgets\StatsOverviewWidget;
use Filament\Widgets\StatsOverviewWidget\Stat;

/**
 * Capital, drawdown and the current cycle.
 */
class NowStats extends StatsOverviewWidget
{
    use InteractsWithPageFilters;
    use ReadsAccount;

    protected static ?int $sort = 2;

    protected ?string $pollingInterval = '10s';

    protected ?string $heading = 'Now';

    /**
     * @return array<Stat>
     */
    protected function getStats(): array
    {
        $view = $this->view();
        $change = $view->change();
        $cycle = $view->openCycle();
        $orders = (int) ($cycle->params['order_count'] ?? 12);

        $stats = [
            Stat::make('Equity, USDC', Num::usd($view->equity()))
                ->description(Num::signedUsd($change).' since the start ('.Num::usd($view->account->start_capital).'), open position included')
                ->color($change < 0 ? 'danger' : ($change > 0 ? 'success' : 'gray')),
            Stat::make('Drawdown now', Num::percent($view->drawdownNow()))
                ->description('Largest so far: '.Num::percent($view->largestDrawdown()).', at the lowest prices held')
                ->color('gray'),
        ];

        if ($cycle === null) {
            $stats[] = Stat::make('Current cycle', 'none open')
                ->description($view->holdMessage() !== null ? 'Waiting for a person: '.$view->holdMessage() : 'The next cycle starts when the checks pass')
                ->color('gray');

            return $stats;
        }

        $stats[] = Stat::make('Cycle '.$cycle->number, $cycle->filled_levels.' of '.$orders.' orders filled')
            ->description('Average price '.Num::price($cycle->average_price).', open result '.Num::signedUsd($view->openResult()).' USDC'
                .($cycle->grid_exhausted_at !== null ? '. Grid exhausted: no more orders, the bot holds the position' : ''))
            ->color($cycle->grid_exhausted_at !== null ? 'warning' : 'gray');
        $stats[] = Stat::make('Take-profit price', Num::price($cycle->take_profit_price))
            ->description('Estimated liquidation price: '.($cycle->liquidation_price === null ? 'none' : Num::price($cycle->liquidation_price))
                .'. Last price '.($view->lastPrice() === null ? '—' : Num::price($view->lastPrice())))
            ->color('gray');

        return $stats;
    }
}

<?php

namespace App\Filament\Widgets;

use App\Support\Num;
use Filament\Widgets\Concerns\InteractsWithPageFilters;
use Filament\Widgets\StatsOverviewWidget;
use Filament\Widgets\StatsOverviewWidget\Stat;
use Illuminate\Support\Str;

/**
 * Results. The closed result never stands alone: a martingale closes almost every cycle in profit, so the largest
 * drawdown, the open result and the longest cycle are always next to it. There is no share of winning trades.
 */
class ResultStats extends StatsOverviewWidget
{
    use InteractsWithPageFilters;
    use ReadsAccount;

    protected static ?int $sort = 3;

    protected ?string $pollingInterval = '30s';

    protected ?string $heading = 'Results';

    protected ?string $description = 'Paper results. They do not predict anything and are not a promise of profit.';

    /**
     * @return int|array<string, int|null>|null
     */
    protected function getColumns(): int|array|null
    {
        return 4;
    }

    /**
     * @return array<Stat>
     */
    protected function getStats(): array
    {
        $view = $this->view();
        $open = $view->openResult();
        $longest = $view->longestSeconds();
        $average = $view->averageResult();

        return [
            Stat::make('Closed result, USDC', Num::signedUsd($view->closedResult))
                ->description($view->closedCycles.' closed '.Str::plural('cycle', $view->closedCycles).($average === null ? '' : ', average '.Num::signedUsd($average)).'. After fees and funding')
                ->color($view->closedResult < 0 ? 'danger' : 'gray'),
            Stat::make('Largest drawdown', Num::percent($view->largestDrawdown()))
                ->description('From the highest equity, at the lowest prices the position was held at')
                ->color('gray'),
            Stat::make('Open result, USDC', Num::signedUsd($open))
                ->description($view->openCycle() === null ? 'No open position' : 'The open position at the last price; not in the closed result')
                ->color($open < 0 ? 'danger' : 'gray'),
            Stat::make('Longest cycle', $longest === null ? '—' : Num::duration($longest))
                ->description($view->longest === null ? 'No closed cycle yet' : 'Cycle '.$view->longest->number.': the position was held all that time')
                ->color('gray'),
            Stat::make('Fees paid, USDC', Num::usd($view->fees))
                ->description('Taker for market orders, maker for grid orders')
                ->color('gray'),
            Stat::make('Funding, USDC', Num::signedUsd($view->funding))
                ->description('Paid every hour while a position is open; a long pays when the rate is positive')
                ->color('gray'),
        ];
    }
}

<?php

namespace App\Console\Commands;

use App\Models\Cycle;
use App\Support\Num;
use App\Telegram\Notifier;
use App\Trading\AccountView;
use Carbon\CarbonImmutable;
use Illuminate\Console\Command;

/**
 * php artisan report:daily — at 00:05 UTC: the live account's past day and totals, in one message.
 */
class DailyReport extends Command
{
    protected $signature = 'report:daily';

    protected $description = 'Queue the daily Telegram report of the live account';

    public function handle(): int
    {
        $this->line(Notifier::queue('daily_report', self::text(CarbonImmutable::now('UTC')))->text);

        return self::SUCCESS;
    }

    /** The report for the UTC day before $now. */
    public static function text(CarbonImmutable $now): string
    {
        $end = $now->utc()->startOfDay();
        $start = $end->subDay();
        $view = AccountView::for('live');
        $day = Cycle::query()->where('account', 'live')->where('status', 'closed')
            ->where('ended_at', '>=', $start)->where('ended_at', '<', $end)->get();
        $dayResult = Num::of('0');
        foreach ($day as $closed) {
            $dayResult += Num::of($closed->result);
        }

        $lines = [
            $start->format('M j, Y').' (UTC). Paper trades, not real money.',
            '',
            'Status: '.$view->status().($view->holdMessage() !== null ? ' — '.$view->holdMessage() : ''),
            'Equity: '.Num::usd($view->equity()).' USDC ('.Num::signedUsd($view->change()).' since the start)',
            'Cycles closed that day: '.$day->count().', result '.Num::signedUsd($dayResult).' USDC',
            'All closed cycles: '.$view->closedCycles.', result '.Num::signedUsd($view->closedResult).' USDC',
            'Largest drawdown so far: '.Num::percent($view->largestDrawdown()).'; now: '.Num::percent($view->drawdownNow()),
            'Longest cycle: '.(($seconds = $view->longestSeconds()) === null ? 'none closed yet' : Num::duration($seconds)),
            'Fees: '.Num::usd($view->fees).' USDC; funding: '.Num::signedUsd($view->funding).' USDC',
        ];
        $cycle = $view->openCycle();
        $lines[] = $cycle === null
            ? 'No open cycle.'
            : 'Open cycle '.$cycle->number.': '.$cycle->filled_levels.' of '.($cycle->params['order_count'] ?? '?')
                .' orders filled, open result '.Num::signedUsd($view->openResult()).' USDC';

        return implode("\n", $lines);
    }
}

<?php

namespace App\Console\Commands;

use App\Filament\Labels;
use App\Models\TelegramMessage;
use App\Telegram\Notifier;
use App\Trading\AccountView;
use Illuminate\Console\Command;

/**
 * php artisan engine:watch — every 10 seconds from the scheduler.
 *
 * What the engine cannot report itself: that it has stopped writing its heartbeat (T17), or that its market data
 * has been old for a while. One message when it happens, one when it is over.
 */
class WatchEngine extends Command
{
    /** Old market data is announced only after this long, so a short hiccup stays quiet. */
    public const STALE_AFTER_SECONDS = 60;

    protected $signature = 'engine:watch';

    protected $description = 'Warn when the live engine is offline or its market data is old';

    public function handle(): int
    {
        $view = AccountView::for('live');
        $state = $view->state;
        if ($state === null) {
            // The engine has never run: nothing to watch yet.
            return self::SUCCESS;
        }

        $offline = $view->isOffline();
        if ($offline && $this->last('engine_offline', 'engine_back') !== 'engine_offline') {
            $since = Labels::utc($state->heartbeat_at, true) ?? 'never';
            Notifier::queue('engine_offline', $state->status === 'stopped'
                ? "The bot was stopped at {$since} and is not trading."
                : "The bot has not answered since {$since}. It is not trading. Check the bot container.");
        } elseif (! $offline && $this->last('engine_offline', 'engine_back') === 'engine_offline') {
            Notifier::queue('engine_back', 'The bot is answering again.');
        }

        $bookAge = $view->secondsSince($state->book_at);
        $candlesAge = $view->secondsSince($state->candles_at);
        // A failing exchange is announced by the engine itself; old data while the exchange answers is not.
        $stale = ! $offline && $state->exchange_ok
            && ($bookAge === null || $bookAge > self::STALE_AFTER_SECONDS || $candlesAge === null || $candlesAge > self::STALE_AFTER_SECONDS);
        $fresh = ! $offline && ! $stale;
        if ($stale && $this->last('data_stale', 'data_fresh') !== 'data_stale') {
            Notifier::queue('data_stale', 'The exchange answers, but the newest market data is more than '
                .self::STALE_AFTER_SECONDS.' seconds old. The bot fills nothing and starts no cycle until it is fresh.');
        } elseif ($fresh && $this->last('data_stale', 'data_fresh') === 'data_stale') {
            Notifier::queue('data_fresh', 'Market data is fresh again.');
        }

        return self::SUCCESS;
    }

    private function last(string ...$kinds): ?string
    {
        return TelegramMessage::query()->whereIn('kind', $kinds)->orderByDesc('id')->value('kind');
    }
}

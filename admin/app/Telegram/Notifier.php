<?php

namespace App\Telegram;

use App\Jobs\SendTelegramMessage;
use App\Models\TelegramMessage;
use Illuminate\Support\Str;

/**
 * Puts a notification in the queue. Only the live account is ever notified; Replay never is.
 */
final class Notifier
{
    public const TITLES = [
        'cycle_started' => 'Cycle started',
        'cycle_closed' => 'Cycle closed',
        'grid_order_filled' => 'Grid order filled',
        'grid_exhausted' => 'Whole grid filled',
        'drawdown' => 'Drawdown alert',
        'emergency_stop' => 'Emergency stop',
        'cycle_refused' => 'No new cycle',
        'exchange_unavailable' => 'Market data failing',
        'exchange_recovered' => 'Market data back',
        'downtime' => 'Bot waits for a person',
        'engine_error' => 'Engine error',
        'second_copy' => 'Second copy refused',
        'engine_offline' => 'Bot offline',
        'engine_back' => 'Bot running again',
        'data_stale' => 'Market data old',
        'data_fresh' => 'Market data fresh again',
        'daily_report' => 'Daily report',
    ];

    /**
     * @param  string  $text  plain text; it is escaped here
     */
    public static function queue(string $kind, string $text, ?int $eventId = null): TelegramMessage
    {
        $title = self::TITLES[$kind] ?? ucfirst(str_replace('_', ' ', $kind));
        $message = TelegramMessage::query()->create([
            'event_id' => $eventId,
            'kind' => $kind,
            'text' => '<b>'.e($title).'</b> · paper trading, HYPE'."\n".e(Str::limit($text, 3500)),
            'driver' => config('telegram.driver') === 'bot' ? 'bot' : 'log',
            'status' => 'queued',
            'created_at' => now('UTC'),
        ]);
        SendTelegramMessage::dispatch($message->id)->afterCommit();

        return $message;
    }
}

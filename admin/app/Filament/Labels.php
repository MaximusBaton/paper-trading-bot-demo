<?php

namespace App\Filament;

use App\Models\Account;
use Carbon\CarbonImmutable;

/**
 * Words for the engine's codes, and times in UTC.
 */
final class Labels
{
    public static function closeReason(?string $reason): string
    {
        return match ($reason) {
            null => 'open',
            'take_profit' => 'take-profit',
            'stop_loss' => 'stop-loss',
            'emergency_stop' => 'emergency stop',
            default => str_replace('_', ' ', $reason),
        };
    }

    public static function closeColor(?string $reason): string
    {
        return match ($reason) {
            null => 'primary',
            'take_profit' => 'success',
            'stop_loss', 'liquidation', 'emergency_stop' => 'danger',
            default => 'gray',
        };
    }

    public static function trigger(string $trigger): string
    {
        return match ($trigger) {
            'book' => 'order book',
            'candle_1m' => '1-minute candle',
            'candle_15m' => '15-minute candle (Replay)',
            default => str_replace('_', ' ', $trigger),
        };
    }

    public static function action(string $action): string
    {
        return ucfirst(str_replace('_', ' ', $action));
    }

    public static function utc(?CarbonImmutable $moment, bool $seconds = false): ?string
    {
        return $moment === null ? null : $moment->format($seconds ? 'M j, Y H:i:s' : 'M j, Y H:i').' UTC';
    }

    /**
     * @return array<string, string>
     */
    public static function accounts(): array
    {
        return Account::query()
            ->orderByRaw("FIELD(code, 'live', 'replay', 'stress')")
            ->get()
            ->mapWithKeys(fn (Account $a): array => [$a->code => $a->is_fictional ? $a->name.' (invented prices)' : $a->name])
            ->all();
    }
}

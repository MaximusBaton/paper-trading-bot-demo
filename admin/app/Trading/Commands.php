<?php

namespace App\Trading;

use App\Models\BotCommand;
use App\Models\User;
use Carbon\CarbonImmutable;

/**
 * The admin panel only asks: the engine reads the command within a second, does it once and marks it done
 * or refused (T18). Until then the command is shown as requested.
 */
final class Commands
{
    public const LABELS = [
        'pause' => 'Pause',
        'resume' => 'Resume',
        'emergency_stop' => 'Emergency stop',
    ];

    public static function request(string $command, User $by): BotCommand
    {
        if (! array_key_exists($command, self::LABELS)) {
            throw new \InvalidArgumentException("Unknown command {$command}");
        }

        return BotCommand::query()->create([
            'command' => $command,
            'requested_by' => $by->email,
            'status' => 'requested',
            'requested_at' => CarbonImmutable::now('UTC'),
        ]);
    }
}

<?php

namespace App\Console\Commands;

use App\Models\Event;
use App\Telegram\Notifier;
use Illuminate\Console\Command;
use Illuminate\Support\Facades\DB;

/**
 * php artisan notifications:send — every 5 seconds from the scheduler.
 *
 * Turns new events of the live account into queued Telegram messages and marks them notified. When the admin
 * panel was down, the events waited in the database and are sent now (T16). Replay events are never sent.
 */
class SendNotifications extends Command
{
    protected $signature = 'notifications:send';

    protected $description = 'Queue Telegram messages for new events of the live account';

    public function handle(): int
    {
        $events = Event::query()
            ->where('account', 'live')
            ->whereNull('notified_at')
            ->orderBy('id')
            ->limit(100)
            ->get();

        foreach ($events as $event) {
            DB::transaction(function () use ($event): void {
                Notifier::queue($event->type, $event->message, $event->id);
                $event->update(['notified_at' => now('UTC')]);
            });
        }

        if ($events->isNotEmpty()) {
            $this->line($events->count().' notifications queued.');
        }

        return self::SUCCESS;
    }
}

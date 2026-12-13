<?php

namespace App\Jobs;

use App\Jobs\Middleware\RespectTelegramRateLimit;
use App\Models\TelegramMessage;
use App\Telegram\BotApi;
use App\Telegram\Exceptions\TelegramException;
use App\Telegram\Exceptions\TelegramRateLimitedException;
use App\Telegram\Exceptions\TelegramUnavailableException;
use Carbon\CarbonImmutable;
use DateTimeInterface;
use Illuminate\Contracts\Queue\ShouldQueue;
use Illuminate\Foundation\Queue\Queueable;
use Throwable;

/**
 * Sends one notification from the queue. While Telegram is down the message waits and is tried again,
 * for up to a day (T16); trading never waits for it: the engine does not know about Telegram at all.
 */
final class SendTelegramMessage implements ShouldQueue
{
    use Queueable;

    public const RETRY_FOR_HOURS = 24;

    /** @var list<int> */
    public array $backoff = [10, 30, 60, 300];

    public function __construct(public readonly int $messageId) {}

    public function retryUntil(): DateTimeInterface
    {
        $message = TelegramMessage::query()->find($this->messageId);
        $from = $message === null ? CarbonImmutable::now('UTC') : $message->created_at;

        return $from->addHours(self::RETRY_FOR_HOURS);
    }

    /**
     * @return list<object>
     */
    public function middleware(): array
    {
        return [new RespectTelegramRateLimit];
    }

    public function handle(BotApi $bot): void
    {
        $message = TelegramMessage::query()->find($this->messageId);
        if ($message === null || in_array($message->status, ['sent', 'failed'], true)) {
            return;
        }

        try {
            $bot->send($message->text);
        } catch (TelegramRateLimitedException|TelegramUnavailableException $e) {
            $message->update(['status' => 'retrying', 'error' => $e->getMessage()]);

            throw $e;
        } catch (TelegramException $e) {
            // A refused message or missing settings will not get better by trying again.
            $this->fail($e);

            return;
        }

        $message->update(['status' => 'sent', 'error' => null, 'sent_at' => now('UTC')]);
    }

    public function failed(?Throwable $exception): void
    {
        TelegramMessage::query()->whereKey($this->messageId)->update([
            'status' => 'failed',
            'error' => $exception instanceof TelegramException ? $exception->getMessage() : 'Not sent within '.self::RETRY_FOR_HOURS.' hours',
        ]);
    }
}

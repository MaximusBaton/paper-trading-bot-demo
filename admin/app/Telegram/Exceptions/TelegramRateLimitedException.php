<?php

namespace App\Telegram\Exceptions;

/**
 * 429 Too Many Requests: wait retry_after seconds before the next call.
 */
class TelegramRateLimitedException extends TelegramException
{
    public function retryAfter(): int
    {
        $seconds = $this->parameters['retry_after'] ?? null;

        return is_int($seconds) && $seconds > 0 ? $seconds : 1;
    }
}

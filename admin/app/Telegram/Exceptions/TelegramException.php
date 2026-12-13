<?php

namespace App\Telegram\Exceptions;

use RuntimeException;

/**
 * A failed Bot API call. The message never contains the bot token.
 */
class TelegramException extends RuntimeException
{
    /**
     * @param  array<string, mixed>  $parameters  ResponseParameters from Telegram
     */
    public function __construct(
        public readonly string $method,
        public readonly int $errorCode,
        public readonly string $description,
        public readonly array $parameters = [],
    ) {
        parent::__construct("Telegram {$method} failed ({$errorCode}): {$description}", $errorCode);
    }

    /**
     * @param  array<string, mixed>  $parameters
     */
    public static function fromError(string $method, int $errorCode, string $description, array $parameters = []): self
    {
        return match (true) {
            $errorCode === 429 => new TelegramRateLimitedException($method, $errorCode, $description, $parameters),
            $errorCode === 0, $errorCode >= 500 => new TelegramUnavailableException($method, $errorCode, $description, $parameters),
            default => new self($method, $errorCode, $description, $parameters),
        };
    }
}

<?php

namespace App\Telegram;

use App\Telegram\Exceptions\TelegramException;

/**
 * Where notifications go. The text is HTML: callers escape what they did not write.
 */
interface BotApi
{
    /**
     * @throws TelegramException
     */
    public function send(string $html): void;
}

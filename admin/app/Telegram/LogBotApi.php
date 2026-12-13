<?php

namespace App\Telegram;

use Illuminate\Support\Facades\Log;

/**
 * TELEGRAM_DRIVER=log: the message goes to the application log only. Nothing leaves the server.
 */
final class LogBotApi implements BotApi
{
    public function send(string $html): void
    {
        Log::info('Telegram message (log driver, not sent)', ['text' => $html]);
    }
}

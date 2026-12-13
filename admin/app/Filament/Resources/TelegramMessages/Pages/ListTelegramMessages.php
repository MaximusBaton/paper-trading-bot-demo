<?php

namespace App\Filament\Resources\TelegramMessages\Pages;

use App\Filament\Resources\TelegramMessages\TelegramMessageResource;
use Filament\Resources\Pages\ListRecords;

class ListTelegramMessages extends ListRecords
{
    protected static string $resource = TelegramMessageResource::class;

    public function getSubheading(): string
    {
        return config('telegram.driver') === 'bot'
            ? 'Sent by the Telegram bot to one chat. The bot only sends: it takes no commands. While Telegram is down, messages wait and are tried again for a day.'
            : 'TELEGRAM_DRIVER=log: messages are written to the application log and shown here; nothing is sent to Telegram.';
    }
}

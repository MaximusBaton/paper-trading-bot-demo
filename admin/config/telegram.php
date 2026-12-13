<?php

return [

    /*
    | log: messages are only written to the application log (and shown on the Notifications page).
    | bot: they are sent to TELEGRAM_CHAT_ID by the bot with TELEGRAM_BOT_TOKEN.
    | The bot only sends; it reads nothing and takes no commands.
    */
    'driver' => env('TELEGRAM_DRIVER', 'log'),

    'bot_token' => env('TELEGRAM_BOT_TOKEN'),

    'chat_id' => env('TELEGRAM_CHAT_ID'),

    'api_url' => env('TELEGRAM_API_URL', 'https://api.telegram.org'),

];

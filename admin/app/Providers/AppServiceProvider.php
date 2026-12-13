<?php

namespace App\Providers;

use App\Telegram\BotApi;
use App\Telegram\HttpBotApi;
use App\Telegram\LogBotApi;
use Illuminate\Support\ServiceProvider;

class AppServiceProvider extends ServiceProvider
{
    /**
     * Register any application services.
     */
    public function register(): void
    {
        $this->app->bind(BotApi::class, fn (): BotApi => config('telegram.driver') === 'bot'
            ? new HttpBotApi(
                (string) config('telegram.bot_token'),
                (string) config('telegram.chat_id'),
                (string) config('telegram.api_url'),
            )
            : new LogBotApi);
    }

    /**
     * Bootstrap any application services.
     */
    public function boot(): void
    {
        //
    }
}

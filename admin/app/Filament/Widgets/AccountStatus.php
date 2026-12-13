<?php

namespace App\Filament\Widgets;

use App\Models\Candle;
use App\Trading\AccountView;
use Filament\Widgets\Concerns\InteractsWithPageFilters;
use Filament\Widgets\Widget;

/**
 * What the bot is doing now, how old its data is, and the last command.
 */
class AccountStatus extends Widget
{
    use InteractsWithPageFilters;
    use ReadsAccount;

    protected static ?int $sort = 1;

    protected int|string|array $columnSpan = 'full';

    protected ?string $pollingInterval = '5s';

    protected string $view = 'filament.widgets.account-status';

    /**
     * @return array<string, mixed>
     */
    protected function getViewData(): array
    {
        $view = $this->view();
        $data = ['view' => $view, 'first' => null, 'last' => null, 'candles' => 0];
        if (! $view->isLive()) {
            $candles = Candle::query()->where('account', $view->account->code)->where('interval', '15m');
            $data['first'] = (clone $candles)->min('open_time');
            $data['last'] = (clone $candles)->max('close_time');
            $data['candles'] = (clone $candles)->count();
        }

        return $data;
    }

    public static function staleBook(AccountView $view): bool
    {
        $age = $view->secondsSince($view->state?->book_at);

        return $age === null || $age > 10;
    }

    public static function staleCandles(AccountView $view): bool
    {
        $age = $view->secondsSince($view->state?->candles_at);

        return $age === null || $age > 30;
    }
}

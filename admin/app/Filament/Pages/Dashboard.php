<?php

namespace App\Filament\Pages;

use App\Models\Account;
use App\Models\User;
use App\Trading\AccountView;
use App\Trading\Commands;
use Filament\Actions\Action;
use Filament\Forms\Components\Select;
use Filament\Notifications\Notification;
use Filament\Pages\Dashboard as BaseDashboard;
use Filament\Pages\Dashboard\Concerns\HasFiltersForm;
use Filament\Schemas\Schema;
use Filament\Support\Icons\Heroicon;

/**
 * The overview: one account at a time, and the three commands for the live one.
 */
class Dashboard extends BaseDashboard
{
    use HasFiltersForm;

    protected static ?string $title = 'Overview';

    protected static ?string $navigationLabel = 'Overview';

    public function filtersForm(Schema $schema): Schema
    {
        return $schema->components([
            Select::make('account')
                ->label('Account')
                ->options(fn (): array => Account::query()
                    ->whereIn('code', AccountView::ACCOUNTS)
                    ->orderByRaw("FIELD(code, 'live', 'replay', 'stress')")
                    ->get()
                    ->mapWithKeys(fn (Account $account): array => [
                        $account->code => $account->is_fictional ? $account->name.' (invented prices)' : $account->name,
                    ])
                    ->all())
                ->default('live')
                ->selectablePlaceholder(false),
        ]);
    }

    public function getColumns(): int
    {
        return 1;
    }

    /**
     * @return list<Action>
     */
    protected function getHeaderActions(): array
    {
        $live = fn (): bool => ($this->filters['account'] ?? 'live') === 'live';

        return [
            $this->command('pause', 'warning', Heroicon::OutlinedPause,
                'The current cycle runs on to its take-profit; no new cycle starts until Resume.')
                ->visible($live),
            $this->command('resume', 'success', Heroicon::OutlinedPlay,
                'New cycles may start again, when the usual checks pass. After an emergency stop, a stop-loss or the 30% drawdown block this is the person\'s decision the bot waits for.')
                ->visible($live),
            $this->command('emergency_stop', 'danger', Heroicon::OutlinedStop,
                'Cancels the grid orders, sells the whole position at market (paper) and starts no new cycle until Resume. Pressing it again changes nothing.')
                ->visible($live),
        ];
    }

    private function command(string $command, string $color, Heroicon $icon, string $explanation): Action
    {
        $label = Commands::LABELS[$command];

        return Action::make($command)
            ->label($label)
            ->color($color)
            ->icon($icon)
            ->requiresConfirmation()
            ->modalHeading($label.'?')
            ->modalDescription($explanation.' The engine confirms when it has done it; until then the command shows as requested.')
            ->modalSubmitActionLabel($label)
            ->action(function () use ($command, $label): void {
                $user = auth()->user();
                if (! $user instanceof User) {
                    return;
                }
                Commands::request($command, $user);
                Notification::make()
                    ->title($label.' requested')
                    ->body('The engine reads commands every second and confirms here.')
                    ->success()
                    ->send();
            });
    }
}

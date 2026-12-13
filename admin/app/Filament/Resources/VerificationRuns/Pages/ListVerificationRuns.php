<?php

namespace App\Filament\Resources\VerificationRuns\Pages;

use App\Filament\Resources\VerificationRuns\VerificationRunResource;
use Filament\Actions\Action;
use Filament\Notifications\Notification;
use Filament\Resources\Pages\ListRecords;
use Filament\Support\Icons\Heroicon;
use Illuminate\Support\Facades\Artisan;

class ListVerificationRuns extends ListRecords
{
    protected static string $resource = VerificationRunResource::class;

    public function getSubheading(): string
    {
        return 'php artisan paper:verify calculates every fill, fee, funding payment, cycle and equity point again from the stored prices and order books, with its own code. It runs every day at 03:00 UTC.';
    }

    /**
     * @return list<Action>
     */
    protected function getHeaderActions(): array
    {
        return [
            Action::make('verify')
                ->label('Check all accounts now')
                ->icon(Heroicon::OutlinedCheckBadge)
                ->action(function (): void {
                    $failed = Artisan::call('paper:verify') !== 0;
                    $notification = Notification::make()->title($failed ? 'Differences found' : 'No differences')->body(trim(Artisan::output()));
                    ($failed ? $notification->danger()->persistent() : $notification->success())->send();
                }),
        ];
    }
}

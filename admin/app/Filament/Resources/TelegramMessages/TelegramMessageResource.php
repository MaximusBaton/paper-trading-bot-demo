<?php

namespace App\Filament\Resources\TelegramMessages;

use App\Filament\Resources\TelegramMessages\Pages\ListTelegramMessages;
use App\Models\TelegramMessage;
use App\Telegram\Notifier;
use BackedEnum;
use Filament\Resources\Resource;
use Filament\Support\Icons\Heroicon;
use Filament\Tables\Columns\TextColumn;
use Filament\Tables\Filters\SelectFilter;
use Filament\Tables\Table;
use Illuminate\Database\Eloquent\Model;

/**
 * Every Telegram notification and whether it went out.
 */
class TelegramMessageResource extends Resource
{
    protected static ?string $model = TelegramMessage::class;

    protected static string|BackedEnum|null $navigationIcon = Heroicon::OutlinedBell;

    protected static ?int $navigationSort = 6;

    protected static ?string $navigationLabel = 'Notifications';

    protected static ?string $modelLabel = 'notification';

    protected static ?string $slug = 'notifications';

    public static function table(Table $table): Table
    {
        return $table
            ->defaultSort('id', 'desc')
            ->poll('10s')
            ->columns([
                TextColumn::make('created_at')->label('Created (UTC)')->dateTime('M j, Y H:i:s'),
                TextColumn::make('kind')
                    ->label('About')
                    ->formatStateUsing(fn (string $state): string => Notifier::TITLES[$state] ?? $state),
                TextColumn::make('text')
                    ->label('Message')
                    ->formatStateUsing(fn (string $state): string => html_entity_decode(strip_tags($state), ENT_QUOTES | ENT_HTML5))
                    ->wrap(),
                TextColumn::make('status')
                    ->label('Delivery')
                    ->state(fn (TelegramMessage $record): string => self::delivery($record))
                    ->badge()
                    ->color(fn (TelegramMessage $record): string => match ($record->status) {
                        'sent' => 'success',
                        'failed' => 'danger',
                        'retrying' => 'warning',
                        default => 'gray',
                    })
                    ->description(fn (TelegramMessage $record): ?string => $record->error),
            ])
            ->filters([
                SelectFilter::make('status')->label('Delivery')->options([
                    'queued' => 'Waiting',
                    'retrying' => 'Telegram did not answer, trying again',
                    'sent' => 'Sent',
                    'failed' => 'Failed',
                ]),
            ]);
    }

    public static function delivery(TelegramMessage $message): string
    {
        return match ($message->status) {
            'sent' => $message->driver === 'log' ? 'written to the log' : 'sent',
            'queued' => 'waiting',
            'retrying' => 'trying again',
            'failed' => 'failed',
            default => $message->status,
        };
    }

    public static function canCreate(): bool
    {
        return false;
    }

    public static function canEdit(Model $record): bool
    {
        return false;
    }

    public static function canDelete(Model $record): bool
    {
        return false;
    }

    public static function getPages(): array
    {
        return ['index' => ListTelegramMessages::route('/')];
    }
}

<?php

namespace App\Filament\Resources\Cycles;

use App\Filament\Labels;
use App\Filament\Resources\Cycles\Pages\ListCycles;
use App\Filament\Resources\Cycles\Pages\ViewCycle;
use App\Filament\Resources\Cycles\RelationManagers\FillsRelationManager;
use App\Models\Cycle;
use App\Support\Num;
use BackedEnum;
use Filament\Actions\ViewAction;
use Filament\Infolists\Components\TextEntry;
use Filament\Resources\Resource;
use Filament\Schemas\Components\Section;
use Filament\Schemas\Schema;
use Filament\Support\Icons\Heroicon;
use Filament\Tables\Columns\TextColumn;
use Filament\Tables\Filters\SelectFilter;
use Filament\Tables\Table;
use Illuminate\Database\Eloquent\Model;

/**
 * Every cycle of every account, with its fills. Read only: the engine writes them.
 */
class CycleResource extends Resource
{
    protected static ?string $model = Cycle::class;

    protected static string|BackedEnum|null $navigationIcon = Heroicon::OutlinedArrowPath;

    protected static ?int $navigationSort = 2;

    protected static ?string $modelLabel = 'cycle';

    public static function table(Table $table): Table
    {
        return $table
            ->defaultSort('number', 'desc')
            ->columns([
                TextColumn::make('number')->label('Cycle')->sortable(),
                TextColumn::make('started_at')->label('Started (UTC)')->dateTime('M j, Y H:i')->sortable(),
                TextColumn::make('ended_at')->label('Ended (UTC)')->dateTime('M j, Y H:i')->placeholder('open'),
                TextColumn::make('filled_levels')
                    ->label('Orders filled')
                    ->state(fn (Cycle $record): string => $record->filled_levels.' of '.($record->params['order_count'] ?? '?')),
                TextColumn::make('average_price')->label('Average price')->formatStateUsing(fn (?string $state): string => Num::price($state)),
                TextColumn::make('fees')->label('Fees')->formatStateUsing(fn (string $state): string => Num::usd($state)),
                TextColumn::make('funding')->label('Funding')->formatStateUsing(fn (string $state): string => Num::signedUsd($state)),
                TextColumn::make('result')
                    ->label('Result, USDC')
                    ->formatStateUsing(fn (?string $state): string => Num::signedUsd($state))
                    ->placeholder('open')
                    ->color(fn (?string $state): ?string => $state !== null && Num::of($state) < 0 ? 'danger' : null)
                    ->sortable(),
                TextColumn::make('max_drawdown')
                    ->label('Largest open loss')
                    ->formatStateUsing(fn (string $state): string => Num::usd($state))
                    ->sortable(),
                TextColumn::make('close_reason')
                    ->label('Closed by')
                    ->state(fn (Cycle $record): string => Labels::closeReason($record->close_reason))
                    ->badge()
                    ->color(fn (Cycle $record): string => Labels::closeColor($record->close_reason)),
            ])
            ->filters([
                SelectFilter::make('account')
                    ->options(fn (): array => Labels::accounts())
                    ->default('live')
                    ->selectablePlaceholder(false),
            ])
            ->recordActions([ViewAction::make()]);
    }

    public static function infolist(Schema $schema): Schema
    {
        return $schema
            ->columns(1)
            ->components([
                Section::make('Cycle')
                    ->description('Times in UTC. Money in USDC, paper.')
                    ->columns(4)
                    ->schema([
                        TextEntry::make('account')->label('Account'),
                        TextEntry::make('started_at')->label('Started')->state(fn (Cycle $record): ?string => Labels::utc($record->started_at, true)),
                        TextEntry::make('ended_at')->label('Ended')->state(fn (Cycle $record): ?string => Labels::utc($record->ended_at, true))->placeholder('still open'),
                        TextEntry::make('close_reason')->label('Closed by')
                            ->state(fn (Cycle $record): string => Labels::closeReason($record->close_reason))
                            ->badge()->color(fn (Cycle $record): string => Labels::closeColor($record->close_reason)),
                        TextEntry::make('capital_at_start')->label('Capital at the start')->formatStateUsing(fn (string $state): string => Num::usd($state)),
                        TextEntry::make('grid_size')->label('Grid size')->formatStateUsing(fn (string $state): string => Num::usd($state)),
                        TextEntry::make('entry_price')->label('Entry price')->formatStateUsing(fn (?string $state): string => Num::plain($state)),
                        TextEntry::make('filled_levels')->label('Orders filled')
                            ->state(fn (Cycle $record): string => $record->filled_levels.' of '.($record->params['order_count'] ?? '?')),
                        TextEntry::make('average_price')->label('Average price')->formatStateUsing(fn (?string $state): string => Num::plain($state))->placeholder('—'),
                        TextEntry::make('take_profit_price')->label('Take-profit price')->formatStateUsing(fn (?string $state): string => Num::plain($state))->placeholder('—'),
                        TextEntry::make('liquidation_price')->label('Estimated liquidation price')->formatStateUsing(fn (?string $state): string => Num::plain($state))->placeholder('none'),
                        TextEntry::make('stop_price')->label('Stop-loss price')->formatStateUsing(fn (?string $state): string => Num::plain($state))->placeholder('no stop-loss'),
                        TextEntry::make('fees')->label('Fees')->formatStateUsing(fn (string $state): string => Num::usd($state, 6)),
                        TextEntry::make('funding')->label('Funding')->formatStateUsing(fn (string $state): string => Num::signedUsd($state, 6)),
                        TextEntry::make('result')->label('Result after fees and funding')->formatStateUsing(fn (?string $state): string => Num::signedUsd($state, 6))->placeholder('still open'),
                        TextEntry::make('max_drawdown')->label('Largest open loss')->formatStateUsing(fn (string $state): string => Num::usd($state, 6)),
                        TextEntry::make('grid_exhausted_at')->label('Grid exhausted')
                            ->state(fn (Cycle $record): ?string => Labels::utc($record->grid_exhausted_at, true))->placeholder('no')->color('warning'),
                    ]),
            ]);
    }

    public static function getRelations(): array
    {
        return [FillsRelationManager::class];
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
        return [
            'index' => ListCycles::route('/'),
            'view' => ViewCycle::route('/{record}'),
        ];
    }
}

<?php

namespace App\Filament\Resources\Decisions;

use App\Filament\Labels;
use App\Filament\Resources\Decisions\Pages\ListDecisions;
use App\Models\Decision;
use BackedEnum;
use Filament\Resources\Resource;
use Filament\Support\Icons\Heroicon;
use Filament\Tables\Columns\TextColumn;
use Filament\Tables\Filters\SelectFilter;
use Filament\Tables\Table;
use Illuminate\Database\Eloquent\Model;

/**
 * Why the engine did what it did, in its own words. Read only.
 */
class DecisionResource extends Resource
{
    protected static ?string $model = Decision::class;

    protected static string|BackedEnum|null $navigationIcon = Heroicon::OutlinedChatBubbleLeftRight;

    protected static ?int $navigationSort = 3;

    public static function table(Table $table): Table
    {
        return $table
            ->defaultSort('id', 'desc')
            ->columns([
                TextColumn::make('decided_at')->label('Time (UTC)')->dateTime('M j, Y H:i:s')->sortable(),
                TextColumn::make('cycle.number')
                    ->label('Cycle')
                    ->placeholder('—'),
                TextColumn::make('action')
                    ->label('Decision')
                    ->formatStateUsing(fn (string $state): string => Labels::action($state))
                    ->badge()
                    ->color('gray'),
                TextColumn::make('reason')->label('Why')->wrap(),
            ])
            ->filters([
                SelectFilter::make('account')
                    ->options(fn (): array => Labels::accounts())
                    ->default('live')
                    ->selectablePlaceholder(false),
                SelectFilter::make('action')
                    ->label('Decision')
                    ->options(fn (): array => Decision::query()->distinct()->orderBy('action')->pluck('action')
                        ->mapWithKeys(fn (string $action): array => [$action => Labels::action($action)])
                        ->all()),
            ]);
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
        return ['index' => ListDecisions::route('/')];
    }
}

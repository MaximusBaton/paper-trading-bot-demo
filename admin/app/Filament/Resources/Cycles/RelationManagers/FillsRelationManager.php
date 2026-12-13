<?php

namespace App\Filament\Resources\Cycles\RelationManagers;

use App\Filament\Labels;
use App\Models\Fill;
use App\Support\Num;
use Filament\Resources\RelationManagers\RelationManager;
use Filament\Tables\Columns\TextColumn;
use Filament\Tables\Table;

/**
 * Every fill of the cycle, with what it was calculated from. paper:verify calculates each one again.
 */
class FillsRelationManager extends RelationManager
{
    protected static string $relationship = 'fills';

    protected static ?string $title = 'Fills';

    public function isReadOnly(): bool
    {
        return true;
    }

    public function table(Table $table): Table
    {
        return $table
            ->recordTitleAttribute('id')
            ->defaultSort('filled_at')
            ->paginated(false)
            ->columns([
                TextColumn::make('id')->label('Fill'),
                TextColumn::make('filled_at')->label('Time (UTC)')->dateTime('M j, Y H:i:s'),
                TextColumn::make('level')
                    ->label('Order')
                    ->state(fn (Fill $record): string => match (true) {
                        $record->side === 'sell' => 'sale of the position',
                        $record->level === 0 => 'order 1, at market',
                        default => 'order '.(($record->level ?? 0) + 1),
                    }),
                TextColumn::make('price')->label('Price')->formatStateUsing(fn (string $state): string => Num::plain($state)),
                TextColumn::make('size')->label('Size, HYPE')->formatStateUsing(fn (string $state): string => Num::plain($state)),
                TextColumn::make('notional')->label('Notional, USDC')->formatStateUsing(fn (string $state): string => Num::usd($state, 4)),
                TextColumn::make('fee')
                    ->label('Fee, USDC')
                    ->state(fn (Fill $record): string => Num::usd($record->fee, 6).' ('.$record->liquidity.')'),
                TextColumn::make('trigger')->label('Filled by')->formatStateUsing(fn (string $state): string => Labels::trigger($state)),
            ]);
    }
}

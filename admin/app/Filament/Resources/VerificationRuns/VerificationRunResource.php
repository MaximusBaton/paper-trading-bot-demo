<?php

namespace App\Filament\Resources\VerificationRuns;

use App\Filament\Labels;
use App\Filament\Resources\VerificationRuns\Pages\ListVerificationRuns;
use App\Filament\Resources\VerificationRuns\Pages\ViewVerificationRun;
use App\Models\VerificationRun;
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
 * Runs of paper:verify: the admin panel calculates the engine's trades again on its own.
 */
class VerificationRunResource extends Resource
{
    protected static ?string $model = VerificationRun::class;

    protected static string|BackedEnum|null $navigationIcon = Heroicon::OutlinedCheckBadge;

    protected static ?int $navigationSort = 5;

    protected static ?string $navigationLabel = 'Reconciliation';

    protected static ?string $modelLabel = 'check';

    protected static ?string $pluralModelLabel = 'Reconciliation';

    protected static ?string $slug = 'reconciliation';

    public static function table(Table $table): Table
    {
        return $table
            ->defaultSort('id', 'desc')
            ->columns([
                TextColumn::make('finished_at')->label('Checked (UTC)')->dateTime('M j, Y H:i:s'),
                TextColumn::make('account')->label('Account'),
                TextColumn::make('cycles_checked')->label('Cycles'),
                TextColumn::make('fills_checked')->label('Fills'),
                TextColumn::make('funding_checked')->label('Funding payments'),
                TextColumn::make('equity_points_checked')->label('Equity points'),
                TextColumn::make('problem_count')
                    ->label('Result')
                    ->state(fn (VerificationRun $record): string => self::result($record))
                    ->badge()
                    ->color(fn (VerificationRun $record): string => $record->problem_count === 0 ? 'success' : 'danger'),
            ])
            ->filters([
                SelectFilter::make('account')->options(fn (): array => Labels::accounts()),
            ])
            ->recordActions([ViewAction::make()]);
    }

    public static function infolist(Schema $schema): Schema
    {
        return $schema
            ->columns(1)
            ->components([
                Section::make('Check')
                    ->columns(4)
                    ->schema([
                        TextEntry::make('account')->label('Account'),
                        TextEntry::make('finished_at')->label('Checked')->state(fn (VerificationRun $record): ?string => Labels::utc($record->finished_at, true)),
                        TextEntry::make('problem_count')->label('Result')
                            ->state(fn (VerificationRun $record): string => self::result($record))
                            ->badge()
                            ->color(fn (VerificationRun $record): string => $record->problem_count === 0 ? 'success' : 'danger'),
                        TextEntry::make('checked')->label('Calculated again')
                            ->state(fn (VerificationRun $record): string => sprintf(
                                '%d cycles, %d fills, %d funding payments, %d equity points',
                                $record->cycles_checked, $record->fills_checked, $record->funding_checked, $record->equity_points_checked,
                            )),
                    ]),
                Section::make('Differences')
                    ->schema([
                        TextEntry::make('problems')
                            ->hiddenLabel()
                            ->listWithLineBreaks()
                            ->placeholder('None: every number matches.'),
                    ]),
            ]);
    }

    public static function result(VerificationRun $run): string
    {
        return match ($run->problem_count) {
            0 => 'no differences',
            1 => '1 difference',
            default => $run->problem_count.' differences',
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
        return [
            'index' => ListVerificationRuns::route('/'),
            'view' => ViewVerificationRun::route('/{record}'),
        ];
    }
}

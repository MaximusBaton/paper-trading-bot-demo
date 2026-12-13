<?php

namespace App\Filament\Pages;

use App\Models\Setting;
use App\Support\Num;
use App\Trading\LossTable;
use App\Trading\StrategySettings;
use BackedEnum;
use Filament\Actions\Action;
use Filament\Forms\Components\TextInput;
use Filament\Notifications\Notification;
use Filament\Pages\Page;
use Filament\Schemas\Components\Actions;
use Filament\Schemas\Components\EmbeddedSchema;
use Filament\Schemas\Components\Form;
use Filament\Schemas\Components\Section;
use Filament\Schemas\Components\View;
use Filament\Schemas\Schema;
use Filament\Support\Icons\Heroicon;
use Illuminate\Validation\ValidationException;

/**
 * The strategy settings, with the limits the engine checks, and what a deep fall costs with them.
 *
 * @property-read Schema $form
 */
class Settings extends Page
{
    private const SECTIONS = [
        'Grid' => ['deposit_fraction', 'leverage', 'max_grid_to_capital', 'order_count', 'grid_overlap', 'martingale', 'density', 'take_profit', 'stop_loss'],
        'Risk limits' => ['drawdown_alert_1', 'drawdown_alert_2', 'drawdown_block'],
        'Fees and Replay' => ['taker_fee', 'maker_fee', 'replay_slippage'],
    ];

    private const HELP = [
        'deposit_fraction' => 'Share of capital used as margin at the start of a cycle.',
        'leverage' => 'Grid size = capital × deposit × leverage. Whole number.',
        'max_grid_to_capital' => 'A cycle does not start when the grid is bigger than this.',
        'order_count' => 'The first at market, the rest limit buys below it.',
        'grid_overlap' => 'From the first order price down to the last order.',
        'martingale' => 'Every next order is this much bigger.',
        'density' => 'Above 1: orders closer together near the first one. At most 2 decimals.',
        'take_profit' => 'Above the average price, before fees.',
        'stop_loss' => 'Below the first order price. Empty: no stop-loss.',
        'drawdown_alert_1' => 'A Telegram message.',
        'drawdown_alert_2' => 'A Telegram message.',
        'drawdown_block' => 'No new cycle until a person presses Resume.',
        'taker_fee' => 'At most 4 decimals.',
        'maker_fee' => 'At most 4 decimals.',
        'replay_slippage' => 'Replay only. At most 4 decimals.',
    ];

    protected static string|BackedEnum|null $navigationIcon = Heroicon::OutlinedCog6Tooth;

    protected static ?int $navigationSort = 4;

    protected static ?string $title = 'Settings';

    protected ?string $subheading = 'New settings apply from the next cycle: a running cycle keeps the copy it started with.';

    /**
     * @var array<string, mixed>|null
     */
    public ?array $data = [];

    public function mount(): void
    {
        $setting = Setting::query()->findOrFail(1);
        $shown = [];
        foreach (array_keys(StrategySettings::LIMITS) as $field) {
            $value = $setting->getAttribute($field);
            $shown[$field] = StrategySettings::toShown($field, $value === null ? null : (string) $value);
        }
        $this->form->fill($shown);
    }

    public function form(Schema $schema): Schema
    {
        $sections = [];
        foreach (self::SECTIONS as $title => $fields) {
            $sections[] = Section::make($title)
                ->columns(3)
                ->schema(array_map(fn (string $field): TextInput => $this->input($field), $fields));
        }

        return $schema->components($sections)->statePath('data');
    }

    public function content(Schema $schema): Schema
    {
        return $schema
            ->components([
                Form::make([EmbeddedSchema::make('form')])
                    ->id('form')
                    ->livewireSubmitHandler('save')
                    ->footer([
                        Actions::make([
                            Action::make('save')->label('Save')->submit('save'),
                        ]),
                    ]),
                Section::make('What a deep fall costs with these settings')
                    ->description('The loss of one cycle when the price falls this far below the first order and the whole grid has filled, as a share of the capital at the start of the cycle. An estimate: exchange rounding, fees and funding are left out. It follows the numbers in the form before they are saved.')
                    ->schema([
                        View::make('filament.pages.loss-table')->viewData(fn (): array => ['table' => $this->lossTable()]),
                    ]),
            ]);
    }

    /**
     * @return array{grid_to_capital: float, rows: list<array{drop: float, loss: float, stopped: bool, liquidated: bool}>, limit: string, over_limit: bool}|null
     */
    public function lossTable(): ?array
    {
        $stored = $this->stored();
        if (StrategySettings::problems($stored) !== []) {
            return null;
        }

        /** @var array<string, string> $stored checked above: only stop_loss may be null */
        $grid = Num::of($stored['deposit_fraction']) * Num::of($stored['leverage']);

        return LossTable::estimate($stored) + [
            'limit' => Num::exact($stored['max_grid_to_capital']),
            'over_limit' => $grid > Num::of($stored['max_grid_to_capital']),
        ];
    }

    public function save(): void
    {
        $this->form->getState();
        $stored = $this->stored();
        $problems = StrategySettings::problems($stored);
        if ($problems !== []) {
            throw ValidationException::withMessages(
                collect($problems)->mapWithKeys(fn (string $message, string $field): array => ['data.'.$field => $message])->all()
            );
        }

        Setting::query()->findOrFail(1)->update($stored);

        Notification::make()->success()->title('Settings saved')->body('They apply from the next cycle.')->send();
    }

    /**
     * The form as stored fractions. A value that is not a number stays null: the form refuses it anyway.
     *
     * @return array<string, string|null>
     */
    private function stored(): array
    {
        $stored = [];
        foreach (array_keys(StrategySettings::LIMITS) as $field) {
            $value = $this->data[$field] ?? null;
            $text = is_scalar($value) ? trim((string) $value) : '';
            $stored[$field] = preg_match('/^\d{1,6}(\.\d{1,16})?$/', $text) === 1 ? StrategySettings::toStored($field, $text) : null;
        }

        return $stored;
    }

    private function input(string $field): TextInput
    {
        $plain = in_array($field, StrategySettings::PLAIN, true);

        return TextInput::make($field)
            ->label(StrategySettings::LABELS[$field])
            ->helperText(self::HELP[$field])
            ->suffix($plain ? (in_array($field, ['leverage', 'max_grid_to_capital'], true) ? 'x' : null) : '%')
            ->required($field !== 'stop_loss')
            ->regex('/^\d{1,6}(\.\d{1,16})?$/')
            ->validationMessages(['regex' => 'A number with a dot, like 0.6'])
            ->live(onBlur: true);
    }
}

<?php

namespace Tests\Feature;

use App\Filament\Pages\Settings;
use App\Models\Setting;
use App\Models\User;
use App\Trading\LossTable;
use App\Trading\StrategySettings;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Livewire\Livewire;
use PHPUnit\Framework\Attributes\DataProvider;
use Tests\TestCase;

/**
 * The Settings page refuses what the engine refuses, stores exact fractions and shows the loss table.
 */
class SettingsTest extends TestCase
{
    use RefreshDatabase;

    public function test_the_limits_are_the_same_as_the_engine_limits(): void
    {
        $python = (string) file_get_contents(base_path('../bot/paperbot/params.py'));
        preg_match_all('/"(\w+)": \(Decimal\("([\d.]+)"\), Decimal\("([\d.]+)"\)\)/', $python, $limits, PREG_SET_ORDER);
        $this->assertSame(1, preg_match('/MAX_DECIMALS = \{([^}]*)\}/', $python, $decimals));
        preg_match_all('/"(\w+)": (\d+)/', $decimals[1] ?? '', $decimalPairs, PREG_SET_ORDER);

        $engine = [];
        foreach ($limits as [, $field, $lowest, $highest]) {
            $engine[$field] = [$lowest, $highest];
        }
        $engineDecimals = [];
        foreach ($decimalPairs as [, $field, $count]) {
            $engineDecimals[$field] = (int) $count;
        }

        $this->assertCount(15, $engine);
        $this->assertSame($engine, StrategySettings::LIMITS);
        $this->assertSame($engineDecimals, StrategySettings::MAX_DECIMALS);
    }

    public function test_the_loss_table_with_the_default_settings_matches_the_readme(): void
    {
        $rows = LossTable::estimate($this->defaults())['rows'];

        $this->assertSame(['35' => '15.1', '50' => '34.7', '60' => '47.7', '70' => '60.8'], collect($rows)
            ->mapWithKeys(fn (array $row): array => [(string) round($row['drop'] * 100) => number_format($row['loss'] * 100, 1)])
            ->all());
    }

    public function test_a_stop_loss_and_a_liquidation_are_shown_in_the_loss_table(): void
    {
        $rows = LossTable::estimate(['stop_loss' => '0.5'] + $this->defaults())['rows'];
        $this->assertFalse($rows[0]['stopped']);
        $this->assertTrue($rows[1]['stopped']);
        $this->assertSame($rows[1]['loss'], $rows[3]['loss']);

        $rows = LossTable::estimate(['leverage' => '20'] + $this->defaults())['rows'];
        $this->assertFalse($rows[0]['liquidated']);
        $this->assertTrue($rows[3]['liquidated']);
        $this->assertSame(1.0, $rows[3]['loss']);
    }

    public function test_the_page_shows_the_stored_settings_as_percentages_and_the_loss_table(): void
    {
        $this->actingAs(User::factory()->admin()->create());

        Livewire::test(Settings::class)
            ->assertSet('data.take_profit', '0.6')
            ->assertSet('data.leverage', '10')
            ->assertSet('data.stop_loss', null)
            ->assertSee('New settings apply from the next cycle')
            ->assertSee('−15.1%')
            ->assertSee('−60.8%');
    }

    public function test_saving_stores_exact_fractions(): void
    {
        $this->actingAs(User::factory()->admin()->create());

        Livewire::test(Settings::class)
            ->set('data.take_profit', '0.75')
            ->set('data.stop_loss', '45')
            ->set('data.taker_fee', '0.0432')
            ->set('data.density', '1.25')
            ->call('save')
            ->assertHasNoErrors();

        $setting = Setting::query()->findOrFail(1);
        $this->assertSame('0.007500000000000000', $setting->take_profit);
        $this->assertSame('0.450000000000000000', $setting->stop_loss);
        $this->assertSame('0.000432000000000000', $setting->taker_fee);
        $this->assertSame('1.250000000000000000', $setting->density);
    }

    /** @return array<string, array{string, string}> */
    public static function refused(): array
    {
        return [
            'leverage above 40' => ['leverage', '41'],
            'leverage not whole' => ['leverage', '2.5'],
            'one order' => ['order_count', '1'],
            'density with 3 decimals' => ['density', '1.255'],
            'fee with 5 decimals in percent' => ['maker_fee', '0.01505'],
            'take-profit 0' => ['take_profit', '0'],
            'stop-loss above the grid depth' => ['stop_loss', '30'],
            'stop-loss 96%' => ['stop_loss', '96'],
            'second alert below the first' => ['drawdown_alert_2', '5'],
            'block below the second alert' => ['drawdown_block', '15'],
            'not a number' => ['grid_overlap', '35%'],
            'negative' => ['martingale', '-1'],
        ];
    }

    #[DataProvider('refused')]
    public function test_settings_the_engine_would_refuse_are_not_saved(string $field, string $value): void
    {
        $this->actingAs(User::factory()->admin()->create());
        $before = Setting::query()->findOrFail(1)->toArray();

        Livewire::test(Settings::class)
            ->set('data.'.$field, $value)
            ->call('save')
            ->assertHasErrors();

        $this->assertSame($before, Setting::query()->findOrFail(1)->toArray());
    }

    public function test_a_grid_above_the_limit_shows_a_warning(): void
    {
        $this->actingAs(User::factory()->admin()->create());

        Livewire::test(Settings::class)
            ->set('data.leverage', '20')
            ->assertSee('above the limit of 1x, so no cycle starts');
    }

    /** @return array<string, string|null> */
    private function defaults(): array
    {
        return [
            'deposit_fraction' => '0.1', 'leverage' => '10', 'max_grid_to_capital' => '1', 'order_count' => '12',
            'grid_overlap' => '0.35', 'martingale' => '0.25', 'density' => '1.6', 'take_profit' => '0.006',
            'stop_loss' => null, 'taker_fee' => '0.00045', 'maker_fee' => '0.00015', 'drawdown_alert_1' => '0.1',
            'drawdown_alert_2' => '0.2', 'drawdown_block' => '0.3', 'replay_slippage' => '0.0005',
        ];
    }
}

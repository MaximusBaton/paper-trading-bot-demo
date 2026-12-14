<?php

namespace Tests\Feature;

use App\Filament\Pages\Dashboard;
use App\Filament\Widgets\AccountStatus;
use App\Filament\Widgets\EquityChart;
use App\Filament\Widgets\NowStats;
use App\Filament\Widgets\PriceChart;
use App\Filament\Widgets\ResultStats;
use App\Models\User;
use App\Trading\AccountView;
use Carbon\CarbonImmutable;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\DB;
use Livewire\Livewire;
use PHPUnit\Framework\Attributes\DataProvider;
use Tests\Concerns\LoadsEngineRows;
use Tests\TestCase;

/**
 * Who may open the admin panel, and the overview of each account.
 */
class AdminPanelTest extends TestCase
{
    use LoadsEngineRows;
    use RefreshDatabase;

    public function test_a_guest_is_sent_to_the_login_page(): void
    {
        $this->get('/')->assertRedirect('/admin');
        $this->get('/admin')->assertRedirect('/admin/login');
    }

    public function test_a_user_who_is_not_an_admin_cannot_open_the_panel(): void
    {
        $this->actingAs(User::factory()->create())->get('/admin')->assertForbidden();
    }

    public function test_the_seeded_admin_opens_the_overview_with_the_paper_trading_notice(): void
    {
        $this->seed();
        $admin = User::query()->where('email', 'admin@example.com')->firstOrFail();

        $this->actingAs($admin)->get('/admin')
            ->assertOk()
            ->assertSee('PAPER TRADING — no real orders')
            ->assertSee('Overview');
    }

    /** @return array<string, array{string}> */
    public static function accounts(): array
    {
        return ['live' => ['live'], 'replay' => ['replay'], 'stress' => ['stress']];
    }

    #[DataProvider('accounts')]
    public function test_every_part_of_the_overview_shows_each_account(string $account): void
    {
        $this->loadEngineRows();
        $this->actingAs(User::factory()->admin()->create());
        $filters = ['pageFilters' => ['account' => $account]];

        Livewire::test(AccountStatus::class, $filters)->assertOk();
        Livewire::test(NowStats::class, $filters)->assertOk()->assertSee('Equity, USDC');
        Livewire::test(ResultStats::class, $filters)->assertOk()
            ->assertSee('Closed result, USDC')
            ->assertSee('Largest drawdown')
            ->assertSee('Open result, USDC')
            ->assertSee('Longest cycle')
            ->assertDontSee('win rate');
        Livewire::test(PriceChart::class, $filters)->assertOk();
        Livewire::test(EquityChart::class, $filters)->assertOk();
    }

    public function test_t17_the_overview_shows_an_engine_without_a_recent_heartbeat_as_offline(): void
    {
        $this->loadEngineRows();
        $this->actingAs(User::factory()->admin()->create());
        $live = ['pageFilters' => ['account' => 'live']];
        $now = CarbonImmutable::now('UTC');
        $heartbeat = fn (int $secondsAgo) => DB::table('engine_state')->updateOrInsert(['account' => 'live'], [
            'status' => 'running',
            'heartbeat_at' => $now->subSeconds($secondsAgo),
            'book_at' => $now,
            'candles_at' => $now,
            'exchange_ok' => true,
            'updated_at' => $now,
        ]);

        $heartbeat(AccountView::OFFLINE_AFTER_SECONDS + 5);
        Livewire::test(AccountStatus::class, $live)
            ->assertSee('offline')
            ->assertSee('It is not trading.');

        $heartbeat(1);
        Livewire::test(AccountStatus::class, $live)
            ->assertSee('running')
            ->assertDontSee('It is not trading.');
    }

    public function test_the_stress_account_is_marked_as_invented(): void
    {
        $this->loadEngineRows();
        $this->actingAs(User::factory()->admin()->create());

        Livewire::test(AccountStatus::class, ['pageFilters' => ['account' => 'stress']])
            ->assertSee('invented prices, not market data');
    }

    public function test_the_commands_are_offered_only_for_the_live_account(): void
    {
        $this->actingAs(User::factory()->admin()->create());

        Livewire::test(Dashboard::class)
            ->assertActionVisible('emergency_stop')
            ->set('filters.account', 'replay')
            ->assertActionHidden('emergency_stop');
    }

    public function test_the_charts_do_not_switch_animation_off_with_false(): void
    {
        // Filament's chart script sets options.animation.duration: with `animation: false` it throws in the browser
        // and the chart never draws, while the page still renders. Found on the screenshot run.
        foreach ([PriceChart::class, EquityChart::class] as $chart) {
            $options = (string) (new \ReflectionMethod($chart, 'getOptions'))->invoke(new $chart);
            $this->assertStringNotContainsString('animation: false', $options);
            $this->assertStringContainsString('animation: { duration: 0 }', $options);
        }
    }

    /** @return array<string, array{string}> */
    public static function runs(): array
    {
        return ['replay' => ['replay'], 'stress' => ['stress']];
    }

    #[DataProvider('runs')]
    public function test_the_price_is_the_thickest_line_drawn_over_the_grid_and_unlike_the_average_price(string $account): void
    {
        $this->loadEngineRows();
        $chart = new PriceChart;
        $chart->pageFilters = ['account' => $account];
        /** @var array{datasets: list<array<string, mixed>>} $data */
        $data = (new \ReflectionMethod($chart, 'getData'))->invoke($chart);
        $price = $data['datasets'][0];
        $others = array_slice($data['datasets'], 1);

        $this->assertSame('Price', $price['label']);
        $this->assertNotEmpty($others);
        $this->assertSame(-1, $price['order'], 'drawn last, over the grid lines');
        foreach ($others as $line) {
            $this->assertGreaterThan($line['borderWidth'], $price['borderWidth'], $line['label']);
        }
        $average = array_values(array_filter($others, fn (array $line): bool => str_starts_with($line['label'], 'Average price')));
        $this->assertCount(1, $average);
        $this->assertNotSame($price['borderColor'], $average[0]['borderColor']);
    }
}

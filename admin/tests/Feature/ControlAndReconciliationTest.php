<?php

namespace Tests\Feature;

use App\Filament\Pages\Dashboard;
use App\Filament\Resources\VerificationRuns\Pages\ListVerificationRuns;
use App\Filament\Widgets\AccountStatus;
use App\Models\BotCommand;
use App\Models\User;
use App\Models\VerificationRun;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\DB;
use Livewire\Livewire;
use Tests\Concerns\LoadsEngineRows;
use Tests\TestCase;

/**
 * Commands from the overview (T18, admin side) and the Reconciliation page.
 */
class ControlAndReconciliationTest extends TestCase
{
    use LoadsEngineRows;
    use RefreshDatabase;

    public function test_t18_a_command_is_shown_as_requested_until_the_engine_answers(): void
    {
        $admin = User::factory()->admin()->create(['email' => 'owner@example.com']);
        $this->actingAs($admin);

        Livewire::test(Dashboard::class)
            ->callAction('emergency_stop')
            ->assertHasNoActionErrors();

        $command = BotCommand::query()->sole();
        $this->assertSame(['emergency_stop', 'requested', 'owner@example.com'], [$command->command, $command->status, $command->requested_by]);
        Livewire::test(AccountStatus::class, ['pageFilters' => ['account' => 'live']])
            ->assertSee('requested')
            ->assertSee('waiting for the engine to confirm');

        // The engine handles it (bot/tests/test_engine_database.py does this for real on MySQL).
        DB::table('bot_commands')->where('id', $command->id)->update([
            'status' => 'done', 'result' => 'emergency stop: 11 grid orders cancelled', 'handled_at' => now('UTC'),
        ]);
        Livewire::test(AccountStatus::class, ['pageFilters' => ['account' => 'live']])
            ->assertDontSee('waiting for the engine to confirm')
            ->assertSee('emergency stop: 11 grid orders cancelled');
    }

    public function test_commands_need_a_confirmation(): void
    {
        $this->actingAs(User::factory()->admin()->create());

        Livewire::test(Dashboard::class)
            ->mountAction('emergency_stop')
            ->assertActionMounted('emergency_stop');
        $this->assertSame(0, BotCommand::query()->count());
    }

    public function test_reconciliation_checks_every_account_and_shows_the_result(): void
    {
        $this->loadEngineRows();
        $this->actingAs(User::factory()->admin()->create());

        Livewire::test(ListVerificationRuns::class)
            ->callAction('verify')
            ->assertNotified('No differences');

        $runs = VerificationRun::query()->orderBy('account')->get();
        $this->assertSame(['live', 'replay', 'stress'], $runs->pluck('account')->all());
        $this->assertSame([0, 0, 0], $runs->pluck('problem_count')->all());
        Livewire::test(ListVerificationRuns::class)
            ->assertCanSeeTableRecords($runs)
            ->assertSee('no differences');
    }

    public function test_reconciliation_names_a_changed_fill(): void
    {
        $this->loadEngineRows();
        $this->actingAs(User::factory()->admin()->create());
        $fill = DB::table('fills')->where('account', 'replay')->where('level', 2)->first();
        $this->assertNotNull($fill);
        DB::table('fills')->where('id', $fill->id)->update(['fee' => '0.5']);

        Livewire::test(ListVerificationRuns::class)
            ->callAction('verify')
            ->assertNotified('Differences found');

        $run = VerificationRun::query()->where('account', 'replay')->sole();
        $this->assertGreaterThan(0, $run->problem_count);
        $this->get('/admin/reconciliation/'.$run->id)
            ->assertOk()
            ->assertSee('fill '.$fill->id);
    }
}

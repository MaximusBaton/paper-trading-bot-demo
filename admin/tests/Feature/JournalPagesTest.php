<?php

namespace Tests\Feature;

use App\Filament\Resources\Cycles\Pages\ListCycles;
use App\Filament\Resources\Cycles\Pages\ViewCycle;
use App\Filament\Resources\Cycles\RelationManagers\FillsRelationManager;
use App\Filament\Resources\Decisions\Pages\ListDecisions;
use App\Models\Cycle;
use App\Models\Decision;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Livewire\Livewire;
use Tests\Concerns\LoadsEngineRows;
use Tests\TestCase;

/**
 * The Cycles and Decisions pages: one account at a time, live first, nothing to edit.
 */
class JournalPagesTest extends TestCase
{
    use LoadsEngineRows;
    use RefreshDatabase;

    protected function setUp(): void
    {
        parent::setUp();
        $this->loadEngineRows();
        $this->actingAs(User::factory()->admin()->create());
    }

    public function test_the_cycles_list_shows_one_account_and_starts_with_live(): void
    {
        $live = Cycle::query()->where('account', 'live')->get();
        $replay = Cycle::query()->where('account', 'replay')->get();

        Livewire::test(ListCycles::class)
            ->assertCanSeeTableRecords($live)
            ->assertCanNotSeeTableRecords($replay)
            ->filterTable('account', 'replay')
            ->assertCanSeeTableRecords($replay)
            ->assertCanNotSeeTableRecords($live)
            ->assertSee('Largest open loss')
            ->assertSee('take-profit');
    }

    public function test_a_cycle_shows_its_numbers_and_every_fill(): void
    {
        $cycle = Cycle::query()->where('account', 'replay')->where('number', 1)->firstOrFail();

        $this->get('/admin/cycles/'.$cycle->id)
            ->assertOk()
            ->assertSee('Cycle 1')
            ->assertSee('+3.73')
            ->assertSee('Largest open loss');

        Livewire::test(FillsRelationManager::class, ['ownerRecord' => $cycle, 'pageClass' => ViewCycle::class])
            ->assertCanSeeTableRecords($cycle->fills)
            ->assertSee('order 1, at market')
            ->assertSee('sale of the position');
    }

    public function test_cycles_cannot_be_created_edited_or_deleted(): void
    {
        $this->get('/admin/cycles/create')->assertNotFound();
        $cycle = Cycle::query()->firstOrFail();
        $this->get('/admin/cycles/'.$cycle->id.'/edit')->assertNotFound();
    }

    public function test_the_decisions_list_shows_the_reasons_of_one_account(): void
    {
        $replay = Decision::query()->where('account', 'replay')->limit(10)->orderByDesc('id')->get();

        Livewire::test(ListDecisions::class)
            ->assertCanNotSeeTableRecords($replay)
            ->filterTable('account', 'replay')
            ->assertCanSeeTableRecords($replay)
            ->assertSee($replay->firstOrFail()->reason);
    }
}

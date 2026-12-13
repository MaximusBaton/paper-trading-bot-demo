<?php

namespace Tests\Feature;

use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Artisan;
use Illuminate\Support\Facades\DB;
use PHPUnit\Framework\Attributes\DataProvider;
use Tests\TestCase;

/**
 * paper:verify on rows the engine wrote for short, hand-written price stories on all three accounts
 * (tests/Fixtures/verify.json, made by bot/tests/make_verify_fixture.py). Clean rows pass;
 * each corrupted value is found and named by its fill, payment, cycle or ledger entry.
 */
class PaperVerifyTest extends TestCase
{
    use RefreshDatabase;

    protected function setUp(): void
    {
        parent::setUp();
        $fixture = json_decode((string) file_get_contents(__DIR__.'/../Fixtures/verify.json'), true);
        foreach ($fixture as $table => $rows) {
            foreach ($rows as $row) {
                DB::table($table)->insert($row);
            }
        }
    }

    public function test_the_engine_rows_pass_on_every_account(): void
    {
        $this->assertSame(0, Artisan::call('paper:verify'));
        $this->assertSame(
            "live: 2 cycles, 6 fills, 1 funding payments, 2 equity points calculated again. Problems: 0.\n".
            "replay: 2 cycles, 17 fills, 2 funding payments, 9 equity points calculated again. Problems: 0.\n".
            "stress: 1 cycles, 13 fills, 1 funding payments, 4 equity points calculated again. Problems: 0.\n",
            Artisan::output(),
        );

        $runs = DB::table('verification_runs')->orderBy('account')->get();
        $this->assertSame(['live', 'replay', 'stress'], $runs->pluck('account')->all());
        $this->assertSame([0, 0, 0], $runs->pluck('problem_count')->all());
    }

    /** @return array<string, array{string, int, string, string, string, string}> */
    public static function corruptions(): array
    {
        return [
            'grid fill fee' => ['fills', 2, 'fee', '0.034554312000000001', 'replay',
                'fill 2 (cycle 1, grid order 2): fee 0.034554312000000001 stored, 0.034554312 calculated'],
            'grid order price' => ['orders', 42, 'price', '97.757', 'live',
                'cycle 1, grid order 3: price 97.757 stored, 97.756 calculated'],
            'stop-loss sale price' => ['fills', 17, 'price', '54.98', 'replay',
                'fill 17 (cycle 2, sale): price 54.98 stored, 54.9725 calculated'],
            'liquidation sale size' => ['fills', 30, 'size', '235', 'stress',
                'fill 30 (cycle 1, sale): size (the whole position) 235 stored, 261.07 calculated'],
            'funding amount' => ['funding_payments', 2, 'amount', '-0.0023', 'replay',
                'funding payment 2 (cycle 2, 2026-12-01 01:00:00.000 UTC): amount -0.0023 stored, -0.0023009375 calculated'],
            'ledger balance' => ['ledger_entries', 6, 'balance_after', '10003.73', 'replay',
                'ledger entry 6: balance after 10003.73 stored, 10003.73066717609095 calculated'],
            'candle low' => ['candles', 2, 'low', '99.3', 'replay',
                'fill 2 (cycle 1, grid order 2): candle low 97 stored, 99.3 calculated'],
            'cycle result' => ['cycles', 3, 'result', '-9483.79', 'stress',
                'cycle 1: result -9483.79 stored, -9483.79326686983854 calculated'],
            'equity point' => ['equity_points', 15, 'equity', '10002.29', 'live',
                'equity point at 2026-12-01 01:07:02.000 UTC: equity 10002.29 stored, 10002.290666108 calculated'],
        ];
    }

    #[DataProvider('corruptions')]
    public function test_a_corrupted_value_is_found_and_named(
        string $table, int $id, string $column, string $value, string $account, string $problem,
    ): void {
        DB::table($table)->where('id', $id)->update([$column => $value]);

        $this->assertSame(1, Artisan::call('paper:verify', ['account' => $account]));

        $this->assertContains($problem, $this->problems($account));
    }

    /** @return array<string, array{string, int, string, string, string, string}> */
    public static function missedEvents(): array
    {
        return [
            'grid order the low went through' => ['candles', 2, 'low', '95', 'replay',
                'cycle 1, grid order 4: the candle at 2026-12-01 00:15:00.000 UTC went below its price 95.67, but it did not fill'],
            'take-profit reached' => ['candles', 3, 'high', '99.9', 'replay',
                'cycle 1: the candle at 2026-12-01 00:30:00.000 UTC reached take-profit 99.44784379, but the cycle was not closed'],
            'stop-loss reached' => ['candles', 7, 'low', '59', 'replay',
                'cycle 2: the candle at 2026-12-01 01:30:00.000 UTC reached the stop-loss 59.72985, but the cycle was not closed by it'],
            'largest open loss of a cycle' => ['cycles', 1, 'max_drawdown', '13', 'replay',
                'cycle 1: largest open loss 13 stored, 13.16848 calculated'],
        ];
    }

    #[DataProvider('missedEvents')]
    public function test_what_should_have_happened_but_did_not_is_found(
        string $table, int $id, string $column, string $value, string $account, string $problem,
    ): void {
        DB::table($table)->where('id', $id)->update([$column => $value]);

        $this->assertSame(1, Artisan::call('paper:verify', ['account' => $account]));

        $this->assertContains($problem, $this->problems($account));
    }

    public function test_a_wrong_largest_drawdown_of_the_account_is_found(): void
    {
        DB::table('engine_state')->where('account', 'replay')->update(['max_drawdown' => '0.27']);

        $this->assertSame(1, Artisan::call('paper:verify', ['account' => 'replay']));

        $this->assertSame(
            ['the account: largest drawdown 0.27 stored, 0.278948077867144238 calculated'],
            $this->problems('replay'),
        );
    }

    public function test_a_cycle_that_could_start_but_did_not_is_found(): void
    {
        // Replay cycle 2 never happened: the candle at 01:00 had no cycle and no reason in the journal.
        foreach (['ledger_entries', 'funding_payments', 'fills', 'decisions', 'orders'] as $table) {
            DB::table($table)->where('cycle_id', 2)->delete();
        }
        DB::table('cycles')->where('id', 2)->delete();

        $this->assertSame(1, Artisan::call('paper:verify', ['account' => 'replay']));

        $this->assertContains(
            'the candle at 2026-12-01 01:00:00.000 UTC: no cycle was open and none started, and no reason was written',
            $this->problems('replay'),
        );
    }

    public function test_an_hour_with_an_open_position_and_no_funding_payment_is_found(): void
    {
        DB::table('ledger_entries')->where('reference', 'funding:1')->delete();
        DB::table('funding_payments')->where('id', 1)->delete();

        $this->assertSame(1, Artisan::call('paper:verify', ['account' => 'replay']));

        $this->assertContains(
            'cycle 1: no funding payment for the hour 2026-12-01 00:00 UTC, although the position was open',
            $this->problems('replay'),
        );
    }

    public function test_a_changed_order_book_in_the_source_of_a_live_fill_is_found(): void
    {
        $source = json_decode((string) DB::table('fills')->where('id', 31)->value('source'), true);
        $source['levels'][0]['size'] = '0.5';
        DB::table('fills')->where('id', 31)->update(['source' => json_encode($source)]);

        $this->assertSame(1, Artisan::call('paper:verify', ['account' => 'live']));

        // Half a HYPE less at 100, so more at 100.1: the same 1.84 HYPE for more money.
        $this->assertSame([
            'fill 31 (cycle 1, order 1, market): notional 184.084 stored, 184.134 calculated',
            'fill 31 (cycle 1, order 1, market): price 100.045652173913043478 stored, 100.072826086956521739 calculated',
        ], $this->problems('live'));
    }

    public function test_a_live_equity_point_is_valued_at_the_best_bid_not_at_a_candle_close(): void
    {
        DB::table('candles')->insert([
            'account' => 'live', 'interval' => '1m', 'open_time' => '2026-12-01 00:06:00.000',
            'close_time' => '2026-12-01 00:06:59.999', 'open' => '99', 'high' => '99', 'low' => '98.95',
            'close' => '98.96', 'volume' => '1',
        ]);

        $this->assertSame(0, Artisan::call('paper:verify', ['account' => 'live']));
    }

    public function test_an_unknown_account_is_refused(): void
    {
        $this->assertSame(1, Artisan::call('paper:verify', ['account' => 'other']));
        $this->assertSame(0, DB::table('verification_runs')->count());
    }

    /** @return list<string> */
    private function problems(string $account): array
    {
        $problems = DB::table('verification_runs')->where('account', $account)->latest('id')->value('problems');

        return json_decode((string) $problems, true);
    }
}

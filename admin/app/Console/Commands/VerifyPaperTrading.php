<?php

namespace App\Console\Commands;

use App\Verification\AccountCheck;
use Illuminate\Console\Command;
use Illuminate\Support\Facades\DB;

/**
 * php artisan paper:verify [account]
 *
 * Calculates every fill, fee, funding payment, cycle total and equity point of an account again
 * from the stored source data (App\Verification\AccountCheck), saves the run in verification_runs,
 * and exits with 1 if anything differs.
 */
class VerifyPaperTrading extends Command
{
    protected $signature = 'paper:verify {account? : live, replay or stress; all three when left out}';

    protected $description = 'Check the engine\'s paper trades independently, from the stored source data';

    public function handle(): int
    {
        $accounts = DB::table('accounts')->orderBy('code')->pluck('code')->all();
        $chosen = $this->argument('account');
        if (is_string($chosen)) {
            if (! in_array($chosen, $accounts, true)) {
                $this->error("Unknown account {$chosen}. Accounts: ".implode(', ', $accounts).'.');

                return self::FAILURE;
            }
            $accounts = [$chosen];
        }

        $problems = 0;
        foreach ($accounts as $account) {
            $problems += $this->verify((string) $account);
        }

        return $problems === 0 ? self::SUCCESS : self::FAILURE;
    }

    private function verify(string $account): int
    {
        $startedAt = now('UTC');
        $check = new AccountCheck($account);
        $check->run();

        DB::table('verification_runs')->insert([
            'account' => $account,
            'started_at' => $startedAt,
            'finished_at' => now('UTC'),
            'cycles_checked' => $check->cyclesChecked,
            'fills_checked' => $check->fillsChecked,
            'funding_checked' => $check->fundingChecked,
            'equity_points_checked' => $check->equityPointsChecked,
            'problem_count' => count($check->problems),
            'problems' => json_encode($check->problems, JSON_THROW_ON_ERROR),
        ]);

        $this->line(sprintf(
            '%s: %d cycles, %d fills, %d funding payments, %d equity points calculated again. Problems: %d.',
            $account,
            $check->cyclesChecked,
            $check->fillsChecked,
            $check->fundingChecked,
            $check->equityPointsChecked,
            count($check->problems),
        ));
        foreach ($check->problems as $problem) {
            $this->error("  {$problem}");
        }

        return count($check->problems);
    }
}

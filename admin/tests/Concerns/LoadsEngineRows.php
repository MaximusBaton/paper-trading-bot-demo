<?php

namespace Tests\Concerns;

use Illuminate\Support\Facades\DB;

/**
 * Rows the engine wrote for short price stories on all three accounts (tests/Fixtures/verify.json,
 * made by bot/tests/make_verify_fixture.py).
 */
trait LoadsEngineRows
{
    protected function loadEngineRows(): void
    {
        $fixture = json_decode((string) file_get_contents(__DIR__.'/../Fixtures/verify.json'), true);
        foreach ($fixture as $table => $rows) {
            foreach ($rows as $row) {
                DB::table($table)->insert($row);
            }
        }
    }
}

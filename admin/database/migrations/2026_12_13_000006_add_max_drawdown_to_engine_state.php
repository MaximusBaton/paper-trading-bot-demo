<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

/*
 * engine_state.max_drawdown: the account's largest drawdown so far, measured at the lowest prices the position
 * was held at (candle lows), against the highest equity before them. The admin panel and the Replay summary
 * show this number. See docs/contract.md.
 */
return new class extends Migration
{
    public function up(): void
    {
        Schema::table('engine_state', function (Blueprint $table) {
            $table->decimal('max_drawdown', 36, 18)->default(0)->after('drawdown_alerted');
        });
    }

    public function down(): void
    {
        Schema::table('engine_state', function (Blueprint $table) {
            $table->dropColumn('max_drawdown');
        });
    }
};

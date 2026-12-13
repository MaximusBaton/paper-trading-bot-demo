<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

/*
 * What the live engine needs after a restart (docs/contract.md, "engine_state"):
 * - closing_reason, closing_price: a sale that must happen but has not yet (stop-loss, liquidation, emergency stop);
 * - processed_until: market data up to this moment has been handled; after a restart the bot catches up from here.
 */
return new class extends Migration
{
    public function up(): void
    {
        Schema::table('engine_state', function (Blueprint $table) {
            $table->string('closing_reason', 16)->nullable()->after('close_pending');
            $table->decimal('closing_price', 36, 18)->nullable()->after('closing_reason');
            $table->dateTime('processed_until', 3)->nullable()->after('closing_price');
        });
    }

    public function down(): void
    {
        Schema::table('engine_state', function (Blueprint $table) {
            $table->dropColumn(['closing_reason', 'closing_price', 'processed_until']);
        });
    }
};

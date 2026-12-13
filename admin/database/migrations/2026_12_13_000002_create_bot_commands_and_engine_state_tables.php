<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

/*
 * bot_commands: the admin panel and Telegram add a command; only the engine marks it handled.
 * engine_state: written by the engine, one row per account. See docs/contract.md.
 */
return new class extends Migration
{
    public function up(): void
    {
        // Commands are for the live account only: Replay does not take commands.
        Schema::create('bot_commands', function (Blueprint $table) {
            $table->id();
            $table->string('command', 32);
            $table->string('source', 16);
            $table->string('requested_by');
            $table->string('status', 16)->default('requested');
            $table->text('result')->nullable();
            $table->dateTime('requested_at', 3);
            $table->dateTime('handled_at', 3)->nullable();

            $table->index(['status', 'id']);
        });

        Schema::create('engine_state', function (Blueprint $table) {
            $table->string('account', 16)->primary();
            $table->string('status', 16);
            $table->string('hold_reason', 32)->nullable();
            $table->text('hold_message')->nullable();
            $table->dateTime('heartbeat_at', 3)->nullable();
            $table->dateTime('book_at', 3)->nullable();
            $table->dateTime('candles_at', 3)->nullable();
            $table->boolean('exchange_ok')->default(true);
            $table->decimal('equity_peak', 36, 18)->nullable();
            $table->decimal('drawdown_base', 36, 18)->nullable();
            $table->decimal('drawdown_alerted', 36, 18)->nullable();
            $table->boolean('close_pending')->default(false);
            $table->dateTime('updated_at', 3);

            $table->foreign('account')->references('code')->on('accounts');
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('engine_state');
        Schema::dropIfExists('bot_commands');
    }
};

<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

/*
 * Written by the engine only. Every row belongs to an account (live, replay, stress),
 * and the account is part of every unique key, so Replay data never mixes with live data.
 * See docs/contract.md for what each column means.
 */
return new class extends Migration
{
    public function up(): void
    {
        Schema::create('candles', function (Blueprint $table) {
            $table->id();
            $table->string('account', 16);
            $table->string('interval', 4);
            $table->dateTime('open_time', 3);
            $table->dateTime('close_time', 3);
            $table->decimal('open', 36, 18);
            $table->decimal('high', 36, 18);
            $table->decimal('low', 36, 18);
            $table->decimal('close', 36, 18);
            $table->decimal('volume', 36, 18);

            $table->foreign('account')->references('code')->on('accounts');
            $table->unique(['account', 'interval', 'open_time']);
        });

        Schema::create('cycles', function (Blueprint $table) {
            $table->id();
            $table->string('account', 16);
            $table->unsignedInteger('number');
            $table->string('status', 16);
            $table->string('close_reason', 32)->nullable();
            $table->dateTime('started_at', 3);
            $table->dateTime('ended_at', 3)->nullable();
            $table->decimal('capital_at_start', 36, 18);
            $table->decimal('grid_size', 36, 18);
            $table->json('params');
            $table->decimal('entry_price', 36, 18)->nullable();
            $table->unsignedTinyInteger('filled_levels')->default(0);
            $table->decimal('position_size', 36, 18)->default(0);
            $table->decimal('position_cost', 36, 18)->default(0);
            $table->decimal('average_price', 36, 18)->nullable();
            $table->decimal('take_profit_price', 36, 18)->nullable();
            $table->decimal('liquidation_price', 36, 18)->nullable();
            $table->decimal('stop_price', 36, 18)->nullable();
            $table->decimal('fees', 36, 18)->default(0);
            $table->decimal('funding', 36, 18)->default(0);
            $table->decimal('result', 36, 18)->nullable();
            $table->decimal('max_drawdown', 36, 18)->default(0);
            $table->dateTime('grid_exhausted_at', 3)->nullable();

            $table->foreign('account')->references('code')->on('accounts');
            $table->unique(['account', 'number']);
        });

        Schema::create('orders', function (Blueprint $table) {
            $table->id();
            $table->string('account', 16);
            $table->foreignId('cycle_id')->constrained();
            $table->unsignedTinyInteger('level')->nullable();
            $table->string('side', 4);
            $table->string('type', 8);
            $table->string('purpose', 16);
            $table->decimal('price', 36, 18)->nullable();
            $table->decimal('size', 36, 18);
            $table->string('status', 16);
            $table->text('status_reason')->nullable();
            $table->dateTime('placed_at', 3);
            $table->dateTime('closed_at', 3)->nullable();

            $table->foreign('account')->references('code')->on('accounts');
            $table->unique(['account', 'cycle_id', 'level']);
        });

        Schema::create('fills', function (Blueprint $table) {
            $table->id();
            $table->string('account', 16);
            $table->foreignId('cycle_id')->constrained();
            $table->foreignId('order_id')->constrained();
            $table->unsignedTinyInteger('level')->nullable();
            $table->string('side', 4);
            $table->string('liquidity', 8);
            $table->decimal('price', 36, 18);
            $table->decimal('size', 36, 18);
            $table->decimal('notional', 36, 18);
            $table->decimal('fee_rate', 36, 18);
            $table->decimal('fee', 36, 18);
            $table->dateTime('filled_at', 3);
            $table->string('trigger', 16);
            $table->json('source');

            $table->foreign('account')->references('code')->on('accounts');
            // T01: a grid level of a cycle fills once. An order fills once.
            $table->unique(['account', 'cycle_id', 'level']);
            $table->unique(['account', 'order_id']);
        });

        Schema::create('funding_payments', function (Blueprint $table) {
            $table->id();
            $table->string('account', 16);
            $table->foreignId('cycle_id')->constrained();
            $table->dateTime('funding_time', 3);
            $table->decimal('rate', 36, 18);
            $table->decimal('price', 36, 18);
            $table->string('price_source', 16);
            $table->decimal('position_size', 36, 18);
            $table->decimal('amount', 36, 18);

            $table->foreign('account')->references('code')->on('accounts');
            // Funding is paid once per hour.
            $table->unique(['account', 'funding_time']);
        });

        Schema::create('ledger_entries', function (Blueprint $table) {
            $table->id();
            $table->string('account', 16);
            $table->foreignId('cycle_id')->nullable()->constrained();
            $table->string('kind', 16);
            $table->string('reference', 64);
            $table->decimal('amount', 36, 18);
            $table->decimal('balance_after', 36, 18);
            $table->dateTime('occurred_at', 3);

            $table->foreign('account')->references('code')->on('accounts');
            $table->unique(['account', 'reference']);
        });

        Schema::create('decisions', function (Blueprint $table) {
            $table->id();
            $table->string('account', 16);
            $table->foreignId('cycle_id')->nullable()->constrained();
            $table->dateTime('decided_at', 3);
            $table->string('action', 48);
            $table->text('reason');
            $table->json('details')->nullable();

            $table->foreign('account')->references('code')->on('accounts');
            $table->index(['account', 'decided_at']);
        });

        Schema::create('events', function (Blueprint $table) {
            $table->id();
            $table->string('account', 16);
            $table->foreignId('cycle_id')->nullable()->constrained();
            $table->string('type', 48);
            $table->text('message');
            $table->json('data')->nullable();
            $table->dateTime('occurred_at', 3);
            // Set by the admin panel once the notification is handled.
            $table->dateTime('notified_at', 3)->nullable();

            $table->foreign('account')->references('code')->on('accounts');
            $table->index(['account', 'notified_at']);
        });

        Schema::create('equity_points', function (Blueprint $table) {
            $table->id();
            $table->string('account', 16);
            $table->dateTime('at', 3);
            $table->decimal('equity', 36, 18);
            $table->decimal('drawdown', 36, 18);

            $table->foreign('account')->references('code')->on('accounts');
            $table->unique(['account', 'at']);
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('equity_points');
        Schema::dropIfExists('events');
        Schema::dropIfExists('decisions');
        Schema::dropIfExists('ledger_entries');
        Schema::dropIfExists('funding_payments');
        Schema::dropIfExists('fills');
        Schema::dropIfExists('orders');
        Schema::dropIfExists('cycles');
        Schema::dropIfExists('candles');
    }
};

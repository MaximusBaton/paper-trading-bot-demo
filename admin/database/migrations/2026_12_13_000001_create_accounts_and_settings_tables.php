<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;

/*
 * Written by the admin panel, read by the engine. See docs/contract.md.
 * Every number that is a price, a size, money or a rate is DECIMAL(36,18): never a float.
 */
return new class extends Migration
{
    public function up(): void
    {
        Schema::create('accounts', function (Blueprint $table) {
            $table->string('code', 16)->primary();
            $table->string('name');
            $table->decimal('start_capital', 36, 18);
            $table->boolean('is_fictional');
            $table->string('description');
            $table->timestamps();
        });

        $now = now();
        DB::table('accounts')->insert([
            [
                'code' => 'live',
                'name' => 'Live data',
                'start_capital' => '10000',
                'is_fictional' => false,
                'description' => 'Real Hyperliquid market data, paper trades.',
                'created_at' => $now,
                'updated_at' => $now,
            ],
            [
                'code' => 'replay',
                'name' => 'Replay: HYPE history',
                'start_capital' => '10000',
                'is_fictional' => false,
                'description' => 'Saved real 15-minute HYPE candles. Fixed slippage instead of an order book.',
                'created_at' => $now,
                'updated_at' => $now,
            ],
            [
                'code' => 'stress',
                'name' => 'Stress: invented crash',
                'start_capital' => '10000',
                'is_fictional' => true,
                'description' => 'Invented prices: a 60% fall without bounces, then a slow recovery.',
                'created_at' => $now,
                'updated_at' => $now,
            ],
        ]);

        // One row (id = 1). The engine reads it when a cycle starts; a running cycle keeps its own copy.
        Schema::create('settings', function (Blueprint $table) {
            $table->id();
            $table->decimal('deposit_fraction', 36, 18);
            $table->unsignedTinyInteger('leverage');
            $table->decimal('max_grid_to_capital', 36, 18);
            $table->unsignedTinyInteger('order_count');
            $table->decimal('grid_overlap', 36, 18);
            $table->decimal('martingale', 36, 18);
            $table->decimal('density', 36, 18);
            $table->decimal('take_profit', 36, 18);
            $table->decimal('stop_loss', 36, 18)->nullable();
            $table->decimal('taker_fee', 36, 18);
            $table->decimal('maker_fee', 36, 18);
            $table->decimal('drawdown_alert_1', 36, 18);
            $table->decimal('drawdown_alert_2', 36, 18);
            $table->decimal('drawdown_block', 36, 18);
            $table->decimal('replay_slippage', 36, 18);
            $table->timestamps();
        });

        DB::table('settings')->insert([
            'id' => 1,
            'deposit_fraction' => '0.1',
            'leverage' => 10,
            'max_grid_to_capital' => '1',
            'order_count' => 12,
            'grid_overlap' => '0.35',
            'martingale' => '0.25',
            'density' => '1.6',
            'take_profit' => '0.006',
            'stop_loss' => null,
            'taker_fee' => '0.00045',
            'maker_fee' => '0.00015',
            'drawdown_alert_1' => '0.1',
            'drawdown_alert_2' => '0.2',
            'drawdown_block' => '0.3',
            'replay_slippage' => '0.0005',
            'created_at' => $now,
            'updated_at' => $now,
        ]);
    }

    public function down(): void
    {
        Schema::dropIfExists('settings');
        Schema::dropIfExists('accounts');
    }
};

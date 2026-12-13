<?php

namespace Tests\Feature;

use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\DB;
use Tests\TestCase;

class SchemaTest extends TestCase
{
    use RefreshDatabase;

    public function test_three_accounts_exist_and_only_stress_is_fictional(): void
    {
        $accounts = DB::table('accounts')->orderBy('code')->pluck('is_fictional', 'code')->all();

        $this->assertEquals(['live' => 0, 'replay' => 0, 'stress' => 1], $accounts);
    }

    public function test_default_settings_are_the_strategy_from_strategy_md(): void
    {
        $settings = DB::table('settings')->where('id', 1)->first();

        $this->assertNotNull($settings);
        $this->assertSame('0.100000000000000000', $settings->deposit_fraction);
        $this->assertSame(10, $settings->leverage);
        $this->assertSame('1.000000000000000000', $settings->max_grid_to_capital);
        $this->assertSame(12, $settings->order_count);
        $this->assertSame('0.350000000000000000', $settings->grid_overlap);
        $this->assertSame('0.250000000000000000', $settings->martingale);
        $this->assertSame('1.600000000000000000', $settings->density);
        $this->assertSame('0.006000000000000000', $settings->take_profit);
        $this->assertNull($settings->stop_loss);
        $this->assertSame('0.000450000000000000', $settings->taker_fee);
        $this->assertSame('0.000150000000000000', $settings->maker_fee);
    }
}

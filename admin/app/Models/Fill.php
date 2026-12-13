<?php

namespace App\Models;

use Carbon\CarbonImmutable;
use Illuminate\Database\Eloquent\Model;

/**
 * A paper fill with the market data it was calculated from. Written by the engine.
 *
 * @property int $id
 * @property string $account
 * @property int $cycle_id
 * @property int $order_id
 * @property int|null $level
 * @property string $side
 * @property string $liquidity
 * @property string $price
 * @property string $size
 * @property string $notional
 * @property string $fee_rate
 * @property string $fee
 * @property CarbonImmutable $filled_at
 * @property string $trigger
 * @property array<string, mixed> $source
 */
class Fill extends Model
{
    protected $table = 'fills';

    public $timestamps = false;

    protected $dateFormat = 'Y-m-d H:i:s.v';

    protected $guarded = [];

    /**
     * @return array<string, string>
     */
    protected function casts(): array
    {
        return [
            'filled_at' => 'immutable_datetime',
            'source' => 'array',
        ];
    }
}

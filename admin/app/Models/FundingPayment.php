<?php

namespace App\Models;

use Carbon\CarbonImmutable;
use Illuminate\Database\Eloquent\Model;

/**
 * Written by the engine.
 *
 * @property int $id
 * @property string $account
 * @property int $cycle_id
 * @property CarbonImmutable $funding_time
 * @property string $rate
 * @property string $price
 * @property string $price_source
 * @property string $position_size
 * @property string $amount
 */
class FundingPayment extends Model
{
    protected $table = 'funding_payments';

    public $timestamps = false;

    protected $dateFormat = 'Y-m-d H:i:s.v';

    protected $guarded = [];

    /**
     * @return array<string, string>
     */
    protected function casts(): array
    {
        return [
            'funding_time' => 'immutable_datetime',
        ];
    }
}

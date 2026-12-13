<?php

namespace App\Models;

use Carbon\CarbonImmutable;
use Illuminate\Database\Eloquent\Model;

/**
 * Written by the engine.
 *
 * @property int $id
 * @property string $account
 * @property CarbonImmutable $at
 * @property string|null $price
 * @property string $equity
 * @property string $drawdown
 */
class EquityPoint extends Model
{
    protected $table = 'equity_points';

    public $timestamps = false;

    protected $dateFormat = 'Y-m-d H:i:s.v';

    protected $guarded = [];

    /**
     * @return array<string, string>
     */
    protected function casts(): array
    {
        return [
            'at' => 'immutable_datetime',
        ];
    }
}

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
 * @property int|null $level
 * @property string $side
 * @property string $type
 * @property string $purpose
 * @property string|null $price
 * @property string $size
 * @property string $status
 * @property string|null $status_reason
 * @property CarbonImmutable $placed_at
 * @property CarbonImmutable|null $closed_at
 */
class Order extends Model
{
    protected $table = 'orders';

    public $timestamps = false;

    protected $dateFormat = 'Y-m-d H:i:s.v';

    protected $guarded = [];

    /**
     * @return array<string, string>
     */
    protected function casts(): array
    {
        return [
            'placed_at' => 'immutable_datetime',
            'closed_at' => 'immutable_datetime',
        ];
    }
}

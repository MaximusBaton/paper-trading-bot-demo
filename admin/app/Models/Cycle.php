<?php

namespace App\Models;

use Carbon\CarbonImmutable;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\HasMany;

/**
 * A cycle: from the market buy to the sale of the whole position. Written by the engine.
 *
 * @property int $id
 * @property string $account
 * @property int $number
 * @property string $status
 * @property string|null $close_reason
 * @property CarbonImmutable $started_at
 * @property CarbonImmutable|null $ended_at
 * @property string $capital_at_start
 * @property string $grid_size
 * @property array<string, mixed> $params
 * @property array<string, mixed>|null $rules
 * @property string|null $entry_price
 * @property int $filled_levels
 * @property string $position_size
 * @property string $position_cost
 * @property string|null $average_price
 * @property string|null $take_profit_price
 * @property string|null $liquidation_price
 * @property string|null $stop_price
 * @property string $fees
 * @property string $funding
 * @property string|null $result
 * @property string $max_drawdown
 * @property CarbonImmutable|null $grid_exhausted_at
 */
class Cycle extends Model
{
    protected $table = 'cycles';

    public $timestamps = false;

    protected $dateFormat = 'Y-m-d H:i:s.v';

    protected $guarded = [];

    /**
     * @return array<string, string>
     */
    protected function casts(): array
    {
        return [
            'started_at' => 'immutable_datetime',
            'ended_at' => 'immutable_datetime',
            'grid_exhausted_at' => 'immutable_datetime',
            'params' => 'array',
            'rules' => 'array',
        ];
    }

    /**
     * @return HasMany<Fill, $this>
     */
    public function fills(): HasMany
    {
        return $this->hasMany(Fill::class)->orderBy('filled_at')->orderBy('id');
    }
}

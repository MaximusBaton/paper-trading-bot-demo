<?php

namespace App\Models;

use Carbon\CarbonImmutable;
use Illuminate\Database\Eloquent\Model;

/**
 * Written by the engine.
 *
 * @property int $id
 * @property string $account
 * @property string $interval
 * @property CarbonImmutable $open_time
 * @property CarbonImmutable $close_time
 * @property string $open
 * @property string $high
 * @property string $low
 * @property string $close
 * @property string $volume
 */
class Candle extends Model
{
    protected $table = 'candles';

    public $timestamps = false;

    protected $dateFormat = 'Y-m-d H:i:s.v';

    protected $guarded = [];

    /**
     * @return array<string, string>
     */
    protected function casts(): array
    {
        return [
            'open_time' => 'immutable_datetime',
            'close_time' => 'immutable_datetime',
        ];
    }
}

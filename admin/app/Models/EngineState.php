<?php

namespace App\Models;

use Carbon\CarbonImmutable;
use Illuminate\Database\Eloquent\Model;

/**
 * Written by the engine, one row per account.
 *
 * @property string $account
 * @property string $status
 * @property string|null $hold_reason
 * @property string|null $hold_message
 * @property CarbonImmutable|null $heartbeat_at
 * @property CarbonImmutable|null $book_at
 * @property CarbonImmutable|null $candles_at
 * @property bool $exchange_ok
 * @property string|null $equity_peak
 * @property string|null $drawdown_base
 * @property string|null $drawdown_alerted
 * @property string|null $max_drawdown
 * @property bool $close_pending
 * @property string|null $closing_reason
 * @property string|null $closing_price
 * @property CarbonImmutable|null $processed_until
 * @property CarbonImmutable $updated_at
 */
class EngineState extends Model
{
    protected $table = 'engine_state';

    protected $primaryKey = 'account';

    protected $keyType = 'string';

    public $incrementing = false;

    public $timestamps = false;

    protected $dateFormat = 'Y-m-d H:i:s.v';

    protected $guarded = [];

    /**
     * @return array<string, string>
     */
    protected function casts(): array
    {
        return [
            'heartbeat_at' => 'immutable_datetime',
            'book_at' => 'immutable_datetime',
            'candles_at' => 'immutable_datetime',
            'processed_until' => 'immutable_datetime',
            'updated_at' => 'immutable_datetime',
            'exchange_ok' => 'boolean',
            'close_pending' => 'boolean',
        ];
    }
}

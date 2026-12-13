<?php

namespace App\Models;

use Carbon\CarbonImmutable;
use Illuminate\Database\Eloquent\Model;

/**
 * Something the owner should hear about. Written by the engine; notified_at is set by the admin panel.
 *
 * @property int $id
 * @property string $account
 * @property int|null $cycle_id
 * @property string $type
 * @property string $message
 * @property array<string, mixed>|null $data
 * @property CarbonImmutable $occurred_at
 * @property CarbonImmutable|null $notified_at
 */
class Event extends Model
{
    protected $table = 'events';

    public $timestamps = false;

    protected $dateFormat = 'Y-m-d H:i:s.v';

    protected $guarded = [];

    /**
     * @return array<string, string>
     */
    protected function casts(): array
    {
        return [
            'occurred_at' => 'immutable_datetime',
            'notified_at' => 'immutable_datetime',
            'data' => 'array',
        ];
    }
}

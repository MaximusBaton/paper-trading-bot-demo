<?php

namespace App\Models;

use Carbon\CarbonImmutable;
use Illuminate\Database\Eloquent\Model;

/**
 * The journal: every decision of the engine with its reason. Written by the engine.
 *
 * @property int $id
 * @property string $account
 * @property int|null $cycle_id
 * @property CarbonImmutable $decided_at
 * @property string $action
 * @property string $reason
 * @property array<string, mixed>|null $details
 */
class Decision extends Model
{
    protected $table = 'decisions';

    public $timestamps = false;

    protected $dateFormat = 'Y-m-d H:i:s.v';

    protected $guarded = [];

    /**
     * @return array<string, string>
     */
    protected function casts(): array
    {
        return [
            'decided_at' => 'immutable_datetime',
            'details' => 'array',
        ];
    }
}

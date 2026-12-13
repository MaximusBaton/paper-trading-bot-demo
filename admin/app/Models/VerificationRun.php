<?php

namespace App\Models;

use Carbon\CarbonImmutable;
use Illuminate\Database\Eloquent\Model;

/**
 * One run of paper:verify for one account.
 *
 * @property int $id
 * @property string $account
 * @property CarbonImmutable $started_at
 * @property CarbonImmutable $finished_at
 * @property int $cycles_checked
 * @property int $fills_checked
 * @property int $funding_checked
 * @property int $equity_points_checked
 * @property int $problem_count
 * @property list<string> $problems
 */
class VerificationRun extends Model
{
    protected $table = 'verification_runs';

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
            'finished_at' => 'immutable_datetime',
            'problems' => 'array',
        ];
    }
}

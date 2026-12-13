<?php

namespace App\Models;

use Carbon\CarbonImmutable;
use Illuminate\Database\Eloquent\Model;

/**
 * A command from the admin panel. Only the engine marks it done or refused (T18).
 *
 * @property int $id
 * @property string $command
 * @property string $requested_by
 * @property string $status
 * @property string|null $result
 * @property CarbonImmutable $requested_at
 * @property CarbonImmutable|null $handled_at
 */
class BotCommand extends Model
{
    protected $table = 'bot_commands';

    public $timestamps = false;

    protected $dateFormat = 'Y-m-d H:i:s.v';

    protected $guarded = [];

    /**
     * @return array<string, string>
     */
    protected function casts(): array
    {
        return [
            'requested_at' => 'immutable_datetime',
            'handled_at' => 'immutable_datetime',
        ];
    }
}

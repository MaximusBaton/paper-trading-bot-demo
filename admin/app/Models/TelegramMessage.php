<?php

namespace App\Models;

use Carbon\CarbonImmutable;
use Illuminate\Database\Eloquent\Model;

/**
 * A notification and its delivery status.
 *
 * @property int $id
 * @property int|null $event_id
 * @property string $kind
 * @property string $text
 * @property string $driver
 * @property string $status
 * @property string|null $error
 * @property CarbonImmutable $created_at
 * @property CarbonImmutable|null $sent_at
 */
class TelegramMessage extends Model
{
    protected $table = 'telegram_messages';

    public $timestamps = false;

    protected $dateFormat = 'Y-m-d H:i:s.v';

    protected $guarded = [];

    /**
     * @return array<string, string>
     */
    protected function casts(): array
    {
        return [
            'created_at' => 'immutable_datetime',
            'sent_at' => 'immutable_datetime',
        ];
    }
}

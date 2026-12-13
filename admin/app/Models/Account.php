<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;

/**
 * live, replay or stress (docs/contract.md, "accounts").
 *
 * @property string $code
 * @property string $name
 * @property string $start_capital
 * @property bool $is_fictional
 * @property string $description
 */
class Account extends Model
{
    protected $table = 'accounts';

    protected $primaryKey = 'code';

    protected $keyType = 'string';

    public $incrementing = false;

    protected $guarded = [];

    /**
     * @return array<string, string>
     */
    protected function casts(): array
    {
        return [
            'is_fictional' => 'boolean',
        ];
    }
}

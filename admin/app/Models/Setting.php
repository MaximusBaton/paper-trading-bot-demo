<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;

/**
 * The one settings row (id 1). The engine reads it when a cycle starts.
 *
 * @property int $id
 * @property string $deposit_fraction
 * @property int $leverage
 * @property string $max_grid_to_capital
 * @property int $order_count
 * @property string $grid_overlap
 * @property string $martingale
 * @property string $density
 * @property string $take_profit
 * @property string|null $stop_loss
 * @property string $taker_fee
 * @property string $maker_fee
 * @property string $drawdown_alert_1
 * @property string $drawdown_alert_2
 * @property string $drawdown_block
 * @property string $replay_slippage
 */
class Setting extends Model
{
    protected $table = 'settings';

    protected $guarded = [];
}

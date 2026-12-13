<?php

namespace App\Trading;

use App\Support\Num;
use BcMath\Number;

/**
 * The limits the engine checks before a cycle (bot/paperbot/params.py), checked here before saving.
 * Values are fractions as stored: 0.006 = 0.6%.
 */
final class StrategySettings
{
    /** Field => [lowest, highest], both included. The same as LIMITS in params.py. */
    public const LIMITS = [
        'deposit_fraction' => ['0.001', '1'],
        'leverage' => ['1', '40'],
        'max_grid_to_capital' => ['0.1', '10'],
        'order_count' => ['2', '50'],
        'grid_overlap' => ['0.01', '0.9'],
        'martingale' => ['0', '1'],
        'density' => ['0.5', '3'],
        'take_profit' => ['0.001', '0.1'],
        'stop_loss' => ['0.01', '0.95'],
        'taker_fee' => ['0', '0.01'],
        'maker_fee' => ['0', '0.01'],
        'drawdown_alert_1' => ['0.01', '0.99'],
        'drawdown_alert_2' => ['0.01', '0.99'],
        'drawdown_block' => ['0.01', '0.99'],
        'replay_slippage' => ['0', '0.01'],
    ];

    /** Shown as plain numbers; every other field is a percentage. */
    public const PLAIN = ['leverage', 'max_grid_to_capital', 'order_count', 'density'];

    /** Whole numbers only. */
    public const WHOLE = ['leverage', 'order_count'];

    /** Most decimals of the stored fraction. */
    public const MAX_DECIMALS = ['density' => 2, 'taker_fee' => 6, 'maker_fee' => 6, 'replay_slippage' => 6];

    public const LABELS = [
        'deposit_fraction' => 'Deposit per cycle',
        'leverage' => 'Leverage',
        'max_grid_to_capital' => 'Largest grid, times capital',
        'order_count' => 'Orders in the grid',
        'grid_overlap' => 'Grid depth',
        'martingale' => 'Martingale',
        'density' => 'Density',
        'take_profit' => 'Take-profit',
        'stop_loss' => 'Stop-loss',
        'taker_fee' => 'Taker fee',
        'maker_fee' => 'Maker fee',
        'drawdown_alert_1' => 'First drawdown alert',
        'drawdown_alert_2' => 'Second drawdown alert',
        'drawdown_block' => 'No new cycles from drawdown',
        'replay_slippage' => 'Replay slippage',
    ];

    /**
     * What the engine would refuse, by field. Empty when all is fine.
     *
     * @param  array<string, string|null>  $values  numeric strings, stop_loss may be null
     * @return array<string, string>
     */
    public static function problems(array $values): array
    {
        $found = [];
        foreach (self::LIMITS as $field => [$lowest, $highest]) {
            $value = $values[$field] ?? null;
            if ($value === null) {
                if ($field !== 'stop_loss') {
                    $found[$field] = self::LABELS[$field].' is required';
                }

                continue;
            }
            $number = Num::of($value);
            if ($number < Num::of($lowest) || $number > Num::of($highest)) {
                $found[$field] = self::LABELS[$field].' must be from '.self::show($field, $lowest).' to '.self::show($field, $highest);
            } elseif (in_array($field, self::WHOLE, true) && ! self::hasAtMost($number, 0)) {
                $found[$field] = self::LABELS[$field].' must be a whole number';
            } elseif (isset(self::MAX_DECIMALS[$field]) && ! self::hasAtMost($number, self::MAX_DECIMALS[$field])) {
                $shownDecimals = self::MAX_DECIMALS[$field] - (in_array($field, self::PLAIN, true) ? 0 : 2);
                $found[$field] = self::LABELS[$field].' may have at most '.$shownDecimals.' decimals';
            }
        }
        if ($found !== []) {
            return $found;
        }
        /** @var array<string, string> $values all present now, except perhaps stop_loss */
        if (($values['stop_loss'] ?? null) !== null && Num::of($values['stop_loss']) <= Num::of($values['grid_overlap'])) {
            $found['stop_loss'] = 'Stop-loss must be further down than the grid depth of '.self::show('grid_overlap', $values['grid_overlap'])
                .': otherwise it would close the position before the last grid order';
        }
        if (Num::of($values['drawdown_alert_1']) >= Num::of($values['drawdown_alert_2'])) {
            $found['drawdown_alert_2'] = 'The second alert must be above the first';
        }
        if (Num::of($values['drawdown_alert_2']) >= Num::of($values['drawdown_block'])) {
            $found['drawdown_block'] = 'No new cycles must start above the second alert';
        }

        return $found;
    }

    /** 0.006 → 0.6%; plain numbers as they are. */
    public static function show(string $field, string $fraction): string
    {
        if (in_array($field, self::PLAIN, true)) {
            return Num::exact($fraction).(in_array($field, ['leverage', 'max_grid_to_capital'], true) ? 'x' : '');
        }

        return self::toShown($field, $fraction).'%';
    }

    /** The stored fraction as the number a person types: 0.006 → 0.6 for percentages. */
    public static function toShown(string $field, ?string $stored): ?string
    {
        if ($stored === null) {
            return null;
        }

        return Num::exact(in_array($field, self::PLAIN, true) ? Num::of($stored) : Num::of($stored) * 100);
    }

    /** The number a person typed as the stored fraction: 0.6 → 0.006 for percentages. Exact. */
    public static function toStored(string $field, ?string $shown): ?string
    {
        if ($shown === null || $shown === '') {
            return null;
        }

        return Num::exact(in_array($field, self::PLAIN, true) ? Num::of($shown) : Num::of($shown) / 100);
    }

    private static function hasAtMost(Number $number, int $decimals): bool
    {
        return $number->round($decimals) == $number;
    }
}

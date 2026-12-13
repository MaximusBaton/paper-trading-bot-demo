<?php

namespace App\Trading;

/**
 * How much of the capital one cycle loses when the price falls through the whole grid: the table on the Settings
 * page and in the README (35% → about 15% with the defaults). An estimate for a person, so float is enough here:
 * it is rounded to 0.1% and never stored. Exchange rounding, fees and funding are left out.
 */
final class LossTable
{
    public const DROPS = [0.35, 0.5, 0.6, 0.7];

    /** Maintenance margin of HYPE when the table was made; the engine reads the exchange's own (T21). */
    public const MAINTENANCE_MARGIN = 0.05;

    /**
     * @param  array<string, string|null>  $settings  stored fractions, as StrategySettings::problems accepts them
     * @return array{grid_to_capital: float, rows: list<array{drop: float, loss: float, stopped: bool, liquidated: bool}>}
     */
    public static function estimate(array $settings): array
    {
        $count = (int) $settings['order_count'];
        $overlap = (float) $settings['grid_overlap'];
        $density = (float) $settings['density'];
        $growth = 1 + (float) $settings['martingale'];
        $stopLoss = $settings['stop_loss'] === null ? null : (float) $settings['stop_loss'];
        // Per 1 USDC of capital, entry price 1.
        $grid = (float) $settings['deposit_fraction'] * (float) $settings['leverage'];

        $weights = [];
        for ($i = 0; $i < $count; $i++) {
            $weights[] = $growth ** $i;
        }
        $total = array_sum($weights);
        $size = 0.0;
        foreach ($weights as $i => $weight) {
            $size += $grid * $weight / $total / (1 - $overlap * ($i / ($count - 1)) ** $density);
        }

        $rows = [];
        foreach (self::DROPS as $drop) {
            $stopped = $stopLoss !== null && $drop >= $stopLoss;
            $at = $stopped ? $stopLoss : $drop;
            $value = $size * (1 - $at);
            $loss = $grid - $value;
            $liquidated = 1 - $loss <= self::MAINTENANCE_MARGIN * $value;
            $rows[] = ['drop' => $drop, 'loss' => $liquidated ? 1.0 : $loss, 'stopped' => $stopped, 'liquidated' => $liquidated];
        }

        return ['grid_to_capital' => $grid, 'rows' => $rows];
    }
}

<?php

namespace App\Support;

use BcMath\Number;
use RoundingMode;

/**
 * Numbers for people, from the DECIMAL strings the engine stores. Never a float.
 */
final class Num
{
    public const MINUS = "\u{2212}";

    public static function of(string|int|Number|null $value): Number
    {
        if ($value instanceof Number) {
            return $value;
        }

        /** @var numeric-string $text DECIMAL columns and the numbers made here */
        $text = $value === null || $value === '' ? '0' : (string) $value;

        return new Number($text);
    }

    /** 10,416.87 */
    public static function usd(string|int|Number|null $value, int $decimals = 2): string
    {
        $number = self::of($value)->round($decimals, RoundingMode::HalfAwayFromZero);
        $text = ltrim($number->value, '-');
        [$whole, $fraction] = array_pad(explode('.', $text, 2), 2, '');
        $whole = strrev(implode(',', str_split(strrev($whole), 3)));
        $fraction = str_pad($fraction, $decimals, '0');
        $sign = $number < 0 ? self::MINUS : '';

        return $sign.$whole.($decimals > 0 ? '.'.$fraction : '');
    }

    /** +415.06, −34.45: the sign is always written, so color is never the only hint. */
    public static function signedUsd(string|int|Number|null $value, int $decimals = 2): string
    {
        $number = self::of($value)->round($decimals, RoundingMode::HalfAwayFromZero);

        return ($number > 0 ? '+' : '').self::usd($number, $decimals);
    }

    /** 0.175447 → 17.5% */
    public static function percent(string|int|Number|null $fraction, int $decimals = 1): string
    {
        return self::usd(self::of($fraction) * 100, $decimals).'%';
    }

    /** A price or size as stored, without trailing zeros: 61.641000000000000000 → 61.641 */
    public static function plain(string|int|Number|null $value): string
    {
        $text = self::exact($value);

        return str_starts_with($text, '-') ? self::MINUS.substr($text, 1) : $text;
    }

    /** The same number as plain ASCII text, for charts: every digit kept, no float. */
    public static function exact(string|int|Number|null $value): string
    {
        $text = self::of($value)->value;

        return str_contains($text, '.') ? rtrim(rtrim($text, '0'), '.') : $text;
    }

    /** A price rounded for display: 4 decimals at most. */
    public static function price(string|int|Number|null $value): string
    {
        return self::plain(self::of($value)->round(4, RoundingMode::HalfAwayFromZero));
    }

    /** 18 days 23 hours; 5 hours 10 minutes; 3 minutes */
    public static function duration(int $seconds): string
    {
        $days = intdiv($seconds, 86400);
        $hours = intdiv($seconds % 86400, 3600);
        $minutes = intdiv($seconds % 3600, 60);
        $part = fn (int $n, string $unit): string => $n.' '.$unit.($n === 1 ? '' : 's');

        return match (true) {
            $days > 0 => $part($days, 'day').' '.$part($hours, 'hour'),
            $hours > 0 => $part($hours, 'hour').' '.$part($minutes, 'minute'),
            $minutes > 0 => $part($minutes, 'minute'),
            default => $part($seconds, 'second'),
        };
    }
}

<?php

namespace App\Verification;

use BcMath\Number;

/** What one cycle holds while paper:verify walks the ledger: built from the fills only. */
final class Position
{
    public Number $size;

    public Number $cost;

    public Number $fees;

    public Number $saleNotional;

    public int $buys = 0;

    public ?string $closedAt = null;

    public ?string $lastGridFillAt = null;

    public function __construct()
    {
        $this->size = new Number(0);
        $this->cost = new Number(0);
        $this->fees = new Number(0);
        $this->saleNotional = new Number(0);
    }

    public function buy(Number $size, Number $notional, Number $fee, string $at): void
    {
        $this->size += $size;
        $this->cost += $notional;
        $this->fees += $fee;
        if ($this->buys > 0) {
            $this->lastGridFillAt = $at;
        }
        $this->buys++;
    }

    public function sell(Number $notional, Number $fee, string $at): void
    {
        $this->saleNotional = $notional;
        $this->fees += $fee;
        $this->closedAt = $at;
    }
}

<?php

namespace App\Trading;

use App\Models\Account;
use App\Models\BotCommand;
use App\Models\Cycle;
use App\Models\EngineState;
use App\Models\EquityPoint;
use App\Support\Num;
use BcMath\Number;
use Carbon\CarbonImmutable;
use Illuminate\Support\Facades\DB;

/**
 * What the overview shows for one account, read from the engine's rows. Nothing here changes trading.
 */
final class AccountView
{
    /** Older heartbeat: the admin panel shows the engine as offline (T17). */
    public const OFFLINE_AFTER_SECONDS = 30;

    public const ACCOUNTS = ['live', 'replay', 'stress'];

    private function __construct(
        public readonly Account $account,
        public readonly ?EngineState $state,
        public readonly ?Cycle $cycle,
        public readonly ?EquityPoint $lastPoint,
        public readonly int $closedCycles,
        public readonly Number $closedResult,
        public readonly Number $fees,
        public readonly Number $funding,
        public readonly ?Cycle $longest,
        public readonly ?BotCommand $lastCommand,
    ) {}

    public static function for(string $code): self
    {
        $account = Account::query()->findOrFail($code);
        $closed = Cycle::query()->where('account', $code)->where('status', 'closed');
        $totals = DB::table('cycles')->where('account', $code)
            ->selectRaw('COALESCE(SUM(fees), 0) AS fees, COALESCE(SUM(funding), 0) AS funding')->first();
        $longest = (clone $closed)
            ->orderByRaw('TIMESTAMPDIFF(MICROSECOND, started_at, ended_at) DESC')
            ->first();

        return new self(
            account: $account,
            state: EngineState::query()->find($code),
            cycle: Cycle::query()->where('account', $code)->orderByDesc('number')->first(),
            lastPoint: EquityPoint::query()->where('account', $code)->orderByDesc('at')->first(),
            closedCycles: (clone $closed)->count(),
            closedResult: Num::of((string) (clone $closed)->sum('result')),
            fees: Num::of(is_object($totals) ? (string) $totals->fees : '0'),
            funding: Num::of(is_object($totals) ? (string) $totals->funding : '0'),
            longest: $longest,
            lastCommand: $code === 'live' ? BotCommand::query()->orderByDesc('id')->first() : null,
        );
    }

    public function isLive(): bool
    {
        return $this->account->code === 'live';
    }

    public function openCycle(): ?Cycle
    {
        return $this->cycle !== null && $this->cycle->status === 'open' ? $this->cycle : null;
    }

    public function equity(): Number
    {
        return Num::of($this->lastPoint !== null ? $this->lastPoint->equity : $this->account->start_capital);
    }

    public function change(): Number
    {
        return $this->equity() - Num::of($this->account->start_capital);
    }

    public function drawdownNow(): Number
    {
        return Num::of($this->lastPoint?->drawdown);
    }

    public function largestDrawdown(): Number
    {
        return Num::of($this->state?->max_drawdown);
    }

    /** The open position at the last valued price: size × price − cost. Zero without a position. */
    public function openResult(): Number
    {
        $cycle = $this->openCycle();
        if ($cycle === null || $this->lastPoint === null || $this->lastPoint->price === null) {
            return new Number('0');
        }

        return Num::of($cycle->position_size) * Num::of($this->lastPoint->price) - Num::of($cycle->position_cost);
    }

    public function lastPrice(): ?string
    {
        return $this->lastPoint?->price;
    }

    public function averageResult(): ?Number
    {
        return $this->closedCycles > 0 ? $this->closedResult->div($this->closedCycles, 18) : null;
    }

    public function longestSeconds(): ?int
    {
        if ($this->longest === null || $this->longest->ended_at === null) {
            return null;
        }

        return (int) $this->longest->started_at->diffInSeconds($this->longest->ended_at);
    }

    /** running, paused, stopped or offline (live); finished (Replay and stress: a finished run). */
    public function status(): string
    {
        if (! $this->isLive()) {
            return 'finished';
        }
        if ($this->state === null || $this->isOffline()) {
            return 'offline';
        }

        return (string) $this->state->status;
    }

    public function isOffline(): bool
    {
        $heartbeat = $this->state?->heartbeat_at;

        return $heartbeat === null || $heartbeat->diffInSeconds(CarbonImmutable::now('UTC')) > self::OFFLINE_AFTER_SECONDS;
    }

    /** Why no new cycle starts, in words; null when nothing holds it. */
    public function holdMessage(): ?string
    {
        return $this->state?->hold_message;
    }

    public function secondsSince(?CarbonImmutable $moment): ?int
    {
        return $moment === null ? null : (int) $moment->diffInSeconds(CarbonImmutable::now('UTC'));
    }
}

@use('App\Filament\Widgets\AccountStatus')
@use('App\Support\Num')
@use('App\Trading\AccountView')
@use('Carbon\CarbonImmutable')
@php
    /** @var \App\Trading\AccountView $view */
    $status = $view->status();
    $statusClass = match ($status) {
        'running' => 'pt-ok',
        'paused' => 'pt-warn',
        'offline' => 'pt-bad',
        default => 'pt-muted',
    };
    $utc = fn (?CarbonImmutable $t): string => $t === null ? '—' : $t->format('M j, Y H:i:s').' UTC';
    $age = fn (?int $s): string => $s === null ? 'none yet' : Num::duration($s).' old';
    $command = $view->lastCommand;
@endphp

<x-filament-widgets::widget>
    <div class="pt-card">
        <div class="pt-row">
            <span class="pt-big">{{ $view->account->name }}</span>
            <span class="pt-badge {{ $statusClass }}">{{ $status }}</span>
            @if ($view->account->is_fictional)
                <span class="pt-badge pt-warn">invented prices, not market data</span>
            @endif
        </div>
        <p class="pt-muted" style="margin-top: 0.25rem">{{ $view->account->description }}</p>

        @if ($view->isLive())
            <div class="pt-row" style="margin-top: 0.75rem">
                <span>Heartbeat: <span class="pt-strong">{{ $view->state?->heartbeat_at === null ? 'never' : Num::duration((int) $view->secondsSince($view->state->heartbeat_at)).' ago' }}</span></span>
                <span>Order book: <span class="{{ AccountStatus::staleBook($view) ? 'pt-warn' : 'pt-strong' }}">{{ $age($view->secondsSince($view->state?->book_at)) }}</span></span>
                <span>1-minute candles: <span class="{{ AccountStatus::staleCandles($view) ? 'pt-warn' : 'pt-strong' }}">{{ $age($view->secondsSince($view->state?->candles_at)) }}</span></span>
            </div>
            @if ($status === 'offline')
                <p class="pt-bad" style="margin-top: 0.5rem">Offline: the engine has not written its heartbeat for more than {{ AccountView::OFFLINE_AFTER_SECONDS }} seconds. It is not trading.</p>
            @elseif ($view->state !== null && ! $view->state->exchange_ok)
                <p class="pt-warn" style="margin-top: 0.5rem">Warning: market data is not coming in. The bot keeps trying and starts no new cycle meanwhile.</p>
            @elseif (AccountStatus::staleBook($view) || AccountStatus::staleCandles($view))
                <p class="pt-warn" style="margin-top: 0.5rem">Warning: market data is old. The bot starts no cycle and fills nothing until it is fresh.</p>
            @endif
            @if ($view->state?->close_pending)
                <p class="pt-warn" style="margin-top: 0.5rem">Warning: a sale ({{ str_replace('_', ' ', (string) $view->state->closing_reason) }}) could not be done yet. The bot tries again with every order book; the position is still open.</p>
            @endif
            @if ($command !== null)
                <p style="margin-top: 0.5rem">
                    Last command: <span class="pt-strong">{{ \App\Trading\Commands::LABELS[$command->command] ?? $command->command }}</span>
                    by {{ $command->requested_by }}, {{ $utc($command->requested_at) }}:
                    @if ($command->status === 'requested')
                        <span class="pt-badge pt-warn">requested</span> <span class="pt-muted">waiting for the engine to confirm</span>
                    @else
                        <span class="pt-badge {{ $command->status === 'done' ? 'pt-ok' : 'pt-bad' }}">{{ $command->status }}</span>
                        <span class="pt-muted">{{ $utc($command->handled_at) }} — {{ $command->result }}</span>
                    @endif
                </p>
            @endif
        @else
            <p style="margin-top: 0.75rem">
                Data: <span class="pt-strong">{{ $first ? CarbonImmutable::parse($first, 'UTC')->format('M j, Y H:i') : '—' }} to {{ $last ? CarbonImmutable::parse($last, 'UTC')->format('M j, Y H:i') : '—' }} UTC</span>,
                {{ $candles }} candles of 15 minutes. Run with <code>docker compose run --rm bot replay{{ $view->account->code === 'stress' ? ' stress' : '' }}</code>.
                No order book in Replay: market orders pay a fixed slippage instead.
            </p>
        @endif

        @if ($view->holdMessage() !== null)
            <p class="pt-warn" style="margin-top: 0.5rem">No new cycle until a person allows it: {{ $view->holdMessage() }}.@if ($view->isLive()) Resume allows it.@endif</p>
        @endif
    </div>
</x-filament-widgets::widget>

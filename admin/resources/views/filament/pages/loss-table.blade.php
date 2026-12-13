@php
    /** @var array{grid_to_capital: float, rows: list<array{drop: float, loss: float, stopped: bool, liquidated: bool}>, limit: string, over_limit: bool}|null $table */
@endphp
@if ($table === null)
    <p class="pt-muted">Fix the numbers in the form to see the table.</p>
@else
    <table class="pt-table">
        <thead>
            <tr>
                <th scope="col">Price below the first order</th>
                <th scope="col">Loss of one cycle, share of capital</th>
                <th scope="col" style="text-align: left">Note</th>
            </tr>
        </thead>
        <tbody>
            @foreach ($table['rows'] as $row)
                <tr>
                    <td>{{ round($row['drop'] * 100) }}%</td>
                    <td>
                        @if ($row['liquidated'])
                            <span class="pt-bad">about the whole capital</span>
                        @else
                            <span class="pt-bad">−{{ number_format($row['loss'] * 100, 1) }}%</span>
                        @endif
                    </td>
                    <td class="pt-muted" style="text-align: left">
                        @if ($row['liquidated'])
                            Liquidated before this point (estimated with a 5% maintenance margin).
                        @elseif ($row['stopped'])
                            The stop-loss closes the position earlier; this is the loss there.
                        @else
                            —
                        @endif
                    </td>
                </tr>
            @endforeach
        </tbody>
    </table>
    <p class="pt-muted" style="margin-top: .75rem">
        Grid size: {{ number_format($table['grid_to_capital'], 2) }}x the capital.
        @if ($table['over_limit'])
            <span class="pt-warn">Warning: above the limit of {{ $table['limit'] }}x, so no cycle starts with these settings.</span>
        @endif
    </p>
@endif

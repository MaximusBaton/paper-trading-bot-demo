<?php

namespace App\Filament\Resources\Decisions\Pages;

use App\Filament\Resources\Decisions\DecisionResource;
use Filament\Resources\Pages\ListRecords;

class ListDecisions extends ListRecords
{
    protected static string $resource = DecisionResource::class;

    public function getSubheading(): string
    {
        return 'Every start, fill, close, skip and stop, with the numbers behind it. Times in UTC.';
    }
}

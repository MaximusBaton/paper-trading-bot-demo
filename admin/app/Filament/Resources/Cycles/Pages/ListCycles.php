<?php

namespace App\Filament\Resources\Cycles\Pages;

use App\Filament\Resources\Cycles\CycleResource;
use Filament\Resources\Pages\ListRecords;

class ListCycles extends ListRecords
{
    protected static string $resource = CycleResource::class;

    public function getSubheading(): string
    {
        return 'Times in UTC. A closed result is shown with the largest open loss the cycle went through.';
    }
}

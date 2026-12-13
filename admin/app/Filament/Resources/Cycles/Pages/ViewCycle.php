<?php

namespace App\Filament\Resources\Cycles\Pages;

use App\Filament\Resources\Cycles\CycleResource;
use App\Models\Cycle;
use Filament\Resources\Pages\ViewRecord;

class ViewCycle extends ViewRecord
{
    protected static string $resource = CycleResource::class;

    public function getTitle(): string
    {
        $record = $this->getRecord();

        return $record instanceof Cycle ? 'Cycle '.$record->number : 'Cycle';
    }
}

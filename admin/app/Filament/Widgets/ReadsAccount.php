<?php

namespace App\Filament\Widgets;

use App\Trading\AccountView;

/**
 * The account chosen at the top of the overview: live, replay or stress.
 */
trait ReadsAccount
{
    protected function accountCode(): string
    {
        $chosen = $this->pageFilters['account'] ?? 'live';

        return in_array($chosen, AccountView::ACCOUNTS, true) ? $chosen : 'live';
    }

    protected function view(): AccountView
    {
        return AccountView::for($this->accountCode());
    }
}

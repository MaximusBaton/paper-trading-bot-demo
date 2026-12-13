<?php

use Illuminate\Support\Facades\Schedule;

// Independent check of the paper trades, once a day (docs/contract.md, "paper:verify").
Schedule::command('paper:verify')->dailyAt('03:00')->withoutOverlapping();

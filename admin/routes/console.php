<?php

use Illuminate\Support\Facades\Schedule;

// Independent check of the paper trades, once a day (docs/contract.md, "paper:verify").
Schedule::command('paper:verify')->dailyAt('03:00')->withoutOverlapping();

// Telegram notifications: new live events, the engine's heartbeat and data age, the daily report.
// Only the admin panel sends them; the engine trades on when the admin panel or Telegram is down (T16).
Schedule::command('notifications:send')->everyFiveSeconds()->withoutOverlapping();
Schedule::command('engine:watch')->everyTenSeconds()->withoutOverlapping();
Schedule::command('report:daily')->dailyAt('00:05');

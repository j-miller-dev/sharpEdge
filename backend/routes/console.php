<?php

use Illuminate\Support\Facades\Schedule;

// The policy decides whether a tick actually spends credits.
Schedule::command('odds:collect')->everyFifteenMinutes()->withoutOverlapping();
Schedule::command('odds:mark-closing')->everyTenMinutes()->withoutOverlapping();

Schedule::command('nhl:load-schedule')->everySixHours()->withoutOverlapping();
Schedule::command('nhl:load-games')->everyThirtyMinutes()->withoutOverlapping();
Schedule::command('nhl:link-odds')->hourly()->withoutOverlapping();

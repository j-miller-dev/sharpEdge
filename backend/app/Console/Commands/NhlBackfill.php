<?php

namespace App\Console\Commands;

use App\Nhl\NhlLoader;
use Carbon\Carbon;
use Illuminate\Console\Command;

class NhlBackfill extends Command
{
    protected $signature = 'nhl:backfill {startYear : Season start year, e.g. 2025 for 2025-26} {--limit=2000 : Max games to load detail for}';

    protected $description = 'Load a whole past season: schedule first, then game detail. Safe to re-run; resumes where it stopped.';

    public function handle(NhlLoader $loader): int
    {
        $y = (int) $this->argument('startYear');
        $this->info('Schedule: '.$loader->loadSchedule(Carbon::create($y, 9, 25), Carbon::create($y + 1, 6, 30)).' games.');
        $this->call('nhl:load-games', ['--limit' => $this->option('limit')]);

        return self::SUCCESS;
    }
}

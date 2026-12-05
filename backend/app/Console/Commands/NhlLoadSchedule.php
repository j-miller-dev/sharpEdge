<?php

namespace App\Console\Commands;

use App\Nhl\NhlLoader;
use Carbon\Carbon;
use Illuminate\Console\Command;

class NhlLoadSchedule extends Command
{
    protected $signature = 'nhl:load-schedule {from? : Y-m-d, default 3 days ago} {to? : Y-m-d, default 10 days ahead}';

    protected $description = 'Load NHL schedule, scores and teams for a date range';

    public function handle(NhlLoader $loader): int
    {
        $from = $this->argument('from') ? Carbon::parse($this->argument('from')) : now()->subDays(3);
        $to = $this->argument('to') ? Carbon::parse($this->argument('to')) : now()->addDays(10);

        $this->info('Upserted '.$loader->loadSchedule($from, $to).' games.');

        return self::SUCCESS;
    }
}

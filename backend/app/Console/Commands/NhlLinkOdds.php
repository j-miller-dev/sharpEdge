<?php

namespace App\Console\Commands;

use App\Nhl\NhlLoader;
use Illuminate\Console\Command;

class NhlLinkOdds extends Command
{
    protected $signature = 'nhl:link-odds';

    protected $description = 'Link stored odds events to NHL games by team name and start time';

    public function handle(NhlLoader $loader): int
    {
        $this->info('Linked '.$loader->linkOddsEvents().' odds events.');

        return self::SUCCESS;
    }
}

<?php

namespace App\Console\Commands;

use App\Odds\ClosingLineMarker;
use Illuminate\Console\Command;

class MarkClosingLines extends Command
{
    protected $signature = 'odds:mark-closing';

    protected $description = 'Flag the last pre-puck-drop snapshot of each price series as the closing line';

    public function handle(ClosingLineMarker $marker): int
    {
        $this->info('Flagged '.$marker->mark(now()).' closing snapshots.');

        return self::SUCCESS;
    }
}

<?php

namespace App\Console\Commands;

use App\Nhl\NhlLoader;
use Carbon\Carbon;
use Illuminate\Console\Command;
use Throwable;

class NhlLoadGames extends Command
{
    protected $signature = 'nhl:load-games {--limit=50 : Max games per run} {--from= : Y-m-d, only games on or after} {--to= : Y-m-d, only games on or before}';

    protected $description = 'Load box scores, play-by-play and shots for finished games not yet loaded';

    public function handle(NhlLoader $loader): int
    {
        $loaded = $failed = 0;

        foreach ($loader->pendingGameIds((int) $this->option('limit'), $this->option('from') ? Carbon::parse($this->option('from')) : null, $this->option('to') ? Carbon::parse($this->option('to')) : null) as $id) {
            try {
                $loader->loadGame($id) ? $loaded++ : null;
            } catch (Throwable $e) {
                $failed++;
                $this->warn("Game {$id}: {$e->getMessage()}"); // retried on the next run
            }
        }

        $this->info("Loaded {$loaded} games, {$failed} failed.");

        return $failed ? self::FAILURE : self::SUCCESS;
    }
}

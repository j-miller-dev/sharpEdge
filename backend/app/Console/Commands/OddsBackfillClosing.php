<?php

namespace App\Console\Commands;

use App\Odds\HistoricalClosingBackfill;
use Carbon\Carbon;
use Illuminate\Console\Command;

class OddsBackfillClosing extends Command
{
    protected $signature = 'odds:backfill-closing {from : Y-m-d} {to : Y-m-d}
        {--regions=eu : Comma list. Pinnacle is usually in eu: run --probe first}
        {--markets=h2h : Comma list. Cost is 10 credits x regions x markets per call}
        {--minutes-before=5 : Snapshot this many minutes before puck drop}
        {--max-credits= : Hard cap for this run (required unless --dry-run)}
        {--dry-run : Print the plan and exact cost; call nothing}
        {--probe : Fetch ONE slot and show which bookmakers come back (e.g. is Pinnacle there?)}';

    protected $description = 'Backfill historical closing lines (paid plan). Resumable; never exceeds --max-credits.';

    public function handle(HistoricalClosingBackfill $backfill): int
    {
        $regions = array_filter(explode(',', $this->option('regions')));
        $markets = array_filter(explode(',', $this->option('markets')));
        $slots = $backfill->pendingSlots(Carbon::parse($this->argument('from')), Carbon::parse($this->argument('to')), $regions, $markets);
        $cost = $backfill->costPerCall($regions, $markets);
        $games = array_sum(array_column($slots, 'games'));

        $this->info(count($slots)." puck-drop slots to fetch ({$games} games) x {$cost} credits = ".count($slots) * $cost.' credits.');

        $bySeason = collect($slots)->groupBy(fn ($s) => $s['slot']->month >= 9 ? $s['slot']->year : $s['slot']->year - 1);
        foreach ($bySeason as $season => $rows) {
            $this->line("  {$season}-".($season + 1).': '.count($rows).' slots, '.count($rows) * $cost.' credits');
        }

        if ($this->option('dry-run') || ! $slots) {
            return self::SUCCESS;
        }

        $max = $this->option('max-credits');
        if (! $this->option('probe') && ($max === null || (int) $max < $cost)) {
            $this->error('Refusing to spend credits without --max-credits=N (at least one call, '.$cost.'). Use --dry-run to see the plan.');

            return self::FAILURE;
        }

        // Probe a mid-list slot: a busy night, not an edge case.
        $todo = $this->option('probe') ? [$slots[intdiv(count($slots), 2)]] : $slots;
        $spent = 0;
        $stored = 0;
        foreach ($todo as $s) {
            if (! $this->option('probe') && $spent + $cost > (int) $max) {
                $this->warn("Stopping: next call would exceed --max-credits={$max} (spent {$spent}). Re-run to resume.");
                break;
            }
            $r = $backfill->fetchSlot($s['slot'], $regions, $markets, (int) $this->option('minutes-before'));
            if ($r['status'] !== 200) {
                $this->error("HTTP {$r['status']}: {$r['message']}");
                $this->line('Nothing recorded for this slot. Historical odds need a paid plan; check the key and plan.');

                return self::FAILURE;
            }
            $spent += $r['credits'];
            $stored += $r['stored'];
            $r['message'] && $this->warn($r['message']);
            if ($this->option('probe')) {
                $this->info('Slot '.$s['slot']->toIso8601ZuluString().": {$r['stored']} events, {$r['credits']} credits.");
                $this->line('Bookmakers returned: '.($r['bookmakers'] ? implode(', ', $r['bookmakers']) : '(none)'));
                $this->line(in_array('pinnacle', $r['bookmakers'], true) ? 'Pinnacle: PRESENT' : 'Pinnacle: NOT in this response for regions='.implode(',', $regions));
            }
        }

        $this->info("Done: {$stored} events stored, {$spent} credits spent this run.");

        return self::SUCCESS;
    }
}

<?php

namespace App\Odds;

use App\Models\OddsEvent;
use Carbon\CarbonInterface;
use Illuminate\Support\Facades\DB;

/**
 * For each started event, flag the last snapshot of every price series
 * captured at or before puck drop as the closing line.
 */
class ClosingLineMarker
{
    /** @return int snapshots flagged */
    public function mark(CarbonInterface $now): int
    {
        $flagged = 0;

        OddsEvent::whereNull('closing_marked_at')->where('commence_time', '<=', $now)->each(function (OddsEvent $event) use ($now, &$flagged) {
            $latest = [];
            DB::table('odds_snapshots')
                ->where('odds_event_id', $event->id)
                ->where('captured_at', '<=', $event->commence_time)
                ->orderByDesc('captured_at')->orderByDesc('id')
                ->get(['id', 'bookmaker_id', 'market', 'selection', 'line'])
                ->each(function ($row) use (&$latest) {
                    $latest[implode('|', [$row->bookmaker_id, $row->market, $row->selection, $row->line])] ??= $row->id;
                });

            foreach (array_chunk(array_values($latest), 500) as $ids) {
                $flagged += DB::table('odds_snapshots')->whereIn('id', $ids)->update(['is_closing' => true]);
            }

            $event->update(['closing_marked_at' => $now]);
        });

        return $flagged;
    }
}

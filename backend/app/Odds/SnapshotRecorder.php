<?php

namespace App\Odds;

use App\Models\Bookmaker;
use App\Models\OddsEvent;
use Carbon\CarbonInterface;
use Illuminate\Support\Facades\DB;

/** Stores one API response as immutable odds snapshots. */
class SnapshotRecorder
{
    /** @return int number of snapshot rows written */
    public function record(array $events, CarbonInterface $capturedAt, ?string $region = null): int
    {
        $written = 0;

        DB::transaction(function () use ($events, $capturedAt, $region, &$written) {
            foreach ($events as $e) {
                $event = OddsEvent::updateOrCreate(
                    ['external_id' => $e['id']],
                    [
                        'sport_key' => $e['sport_key'],
                        'home_team' => $e['home_team'],
                        'away_team' => $e['away_team'],
                        'commence_time' => $e['commence_time'],
                    ],
                );

                $rows = [];
                foreach ($e['bookmakers'] ?? [] as $b) {
                    $book = Bookmaker::firstOrCreate(
                        ['key' => $b['key']],
                        ['title' => $b['title'], 'first_seen_region' => $region],
                    );

                    foreach ($b['markets'] ?? [] as $m) {
                        foreach ($m['outcomes'] ?? [] as $o) {
                            $rows[] = [
                                'odds_event_id' => $event->id,
                                'bookmaker_id' => $book->id,
                                'market' => $m['key'],
                                'selection' => $o['name'],
                                'line' => $o['point'] ?? null,
                                'price' => $o['price'],
                                'bookmaker_updated_at' => $m['last_update'] ?? $b['last_update'] ?? null,
                                'captured_at' => $capturedAt,
                                'is_closing' => false,
                            ];
                        }
                    }
                }

                foreach (array_chunk($rows, 500) as $chunk) {
                    DB::table('odds_snapshots')->insert($chunk);
                }
                $written += count($rows);
            }
        });

        return $written;
    }
}

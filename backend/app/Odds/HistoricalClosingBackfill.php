<?php

namespace App\Odds;

use App\Models\ApiUsageLog;
use Carbon\Carbon;
use Illuminate\Support\Facades\DB;

/**
 * Backfills closing lines: one historical snapshot a few minutes before each distinct NHL puck-drop time.
 * A snapshot holds every event the provider lists at that moment, so we keep only the games starting in that slot.
 */
class HistoricalClosingBackfill
{
    public function __construct(private OddsApiClient $api) {}

    /** Distinct puck-drop times (UTC) of finished games in [from, to] not yet fetched for these regions and markets. */
    public function pendingSlots(Carbon $from, Carbon $to, array $regions, array $markets): array
    {
        $done = DB::table('odds_backfill_slots')->where('regions', $this->key($regions))->where('markets', $this->key($markets))
            ->pluck('slot_time')->map(fn ($t) => Carbon::parse($t, 'UTC')->timestamp)->flip();

        return DB::table('games')->whereBetween('starts_at', [$from->copy()->startOfDay(), $to->copy()->endOfDay()])
            ->whereIn('state', ['OFF', 'FINAL'])->where('game_type', 2)
            ->selectRaw('starts_at, count(*) as games')->groupBy('starts_at')->orderBy('starts_at')->get()
            ->reject(fn ($r) => $done->has(Carbon::parse($r->starts_at, 'UTC')->timestamp))
            ->map(fn ($r) => ['slot' => Carbon::parse($r->starts_at, 'UTC'), 'games' => (int) $r->games])->values()->all();
    }

    public function costPerCall(array $regions, array $markets): int
    {
        return 10 * count($regions) * count($markets);
    }

    /**
     * Fetch one slot. Returns ['status', 'stored', 'credits', 'bookmakers', 'message'].
     * Nothing is recorded as done unless the provider answered 200.
     */
    public function fetchSlot(Carbon $slot, array $regions, array $markets, int $minutesBefore): array
    {
        $r = $this->api->fetchHistoricalOdds($slot->copy()->subMinutes($minutesBefore), $regions, $markets);
        $now = now();

        ApiUsageLog::create([
            'endpoint' => 'odds-historical', 'params' => $r['params'], 'http_status' => $r['status'],
            'credits_used' => $r['credits_used'] ?? ($r['status'] === 200 ? $this->costPerCall($regions, $markets) : 0),
            'credits_remaining' => $r['credits_remaining'],
            'note' => $r['status'] === 200 ? "slot {$slot->toIso8601ZuluString()}" : "slot {$slot->toIso8601ZuluString()}: ".($r['message'] ?? 'failed'),
            'captured_at' => $now,
        ]);

        if ($r['status'] !== 200) {
            return ['status' => $r['status'], 'stored' => 0, 'credits' => 0, 'bookmakers' => [], 'message' => $r['message']];
        }

        $snapshotTime = Carbon::parse($r['snapshot_time']);
        // Keep only games starting in this slot; others in the snapshot would be mislabelled as "closing".
        $events = array_values(array_filter($r['events'], fn ($e) => abs(Carbon::parse($e['commence_time'])->diffInMinutes($slot, true)) < 1));
        $stale = $snapshotTime->lt($slot->copy()->subMinutes(30)); // provider gap: not a trustworthy closing line

        $stored = 0;
        if (! $stale && $events) {
            app(SnapshotRecorder::class)->record($events, $snapshotTime, $regions[0]);
            $ids = DB::table('odds_events')->whereIn('external_id', array_column($events, 'id'))->pluck('id');
            DB::table('odds_snapshots')->whereIn('odds_event_id', $ids)->where('captured_at', $snapshotTime)->update(['is_closing' => true]);
            DB::table('odds_events')->whereIn('id', $ids)->update(['closing_marked_at' => $now]);
            $stored = count($events);
        }

        DB::table('odds_backfill_slots')->upsert([[
            'slot_time' => $slot, 'regions' => $this->key($regions), 'markets' => $this->key($markets),
            'snapshot_time' => $snapshotTime, 'events_stored' => $stored, 'credits_used' => $r['credits_used'], 'fetched_at' => $now,
        ]], ['slot_time', 'regions', 'markets'], ['snapshot_time', 'events_stored', 'credits_used', 'fetched_at']);

        $books = collect($events)->flatMap(fn ($e) => array_column($e['bookmakers'] ?? [], 'key'))->unique()->sort()->values()->all();

        return ['status' => 200, 'stored' => $stored, 'credits' => $r['credits_used'] ?? $this->costPerCall($regions, $markets),
            'bookmakers' => $books, 'message' => $stale ? "snapshot {$snapshotTime->toIso8601ZuluString()} is more than 30 min before puck drop; skipped" : null];
    }

    private function key(array $parts): string
    {
        $parts = array_values($parts);
        sort($parts);

        return implode(',', $parts);
    }
}

<?php

namespace Tests\Feature;

use App\Models\ApiUsageLog;
use App\Models\OddsEvent;
use App\Models\OddsSnapshot;
use App\Odds\CollectionPolicy;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Http;
use Tests\TestCase;

class HistoricalBackfillTest extends TestCase
{
    use RefreshDatabase;

    private const SLOT_A = '2025-01-10 00:00:00'; // two games drop together
    private const SLOT_B = '2025-01-10 02:00:00'; // one game

    protected function setUp(): void
    {
        parent::setUp();
        config(['odds.api_key' => 'test-key']);
        $mk = fn ($id, $at, $type = 2, $state = 'OFF') => DB::table('games')->insert([
            'id' => $id, 'season' => 20242025, 'game_type' => $type, 'starts_at' => $at, 'state' => $state,
            'home_team_id' => 1, 'away_team_id' => 2, 'created_at' => now(), 'updated_at' => now(),
        ]);
        $mk(1, self::SLOT_A);
        $mk(2, self::SLOT_A);
        $mk(3, self::SLOT_B);
        $mk(4, '2025-01-11 00:00:00', 1);        // preseason: ignored
        $mk(5, '2025-01-12 00:00:00', 2, 'FUT'); // not finished: ignored
    }

    private function event(string $id, string $commence, float $price = 1.9): array
    {
        return ['id' => $id, 'sport_key' => 'icehockey_nhl', 'commence_time' => $commence, 'home_team' => 'Toronto Maple Leafs', 'away_team' => 'Boston Bruins',
            'bookmakers' => [['key' => 'pinnacle', 'title' => 'Pinnacle', 'last_update' => '2025-01-09T23:56:00Z',
                'markets' => [['key' => 'h2h', 'outcomes' => [['name' => 'Toronto Maple Leafs', 'price' => $price], ['name' => 'Boston Bruins', 'price' => 2.0]]]]]]];
    }

    private function fakeSnapshots(): void
    {
        // The provider returns every event it lists at that moment, including games starting later.
        Http::fake(function ($request) {
            parse_str(parse_url($request->url(), PHP_URL_QUERY), $q);
            $at = $q['date'];
            $data = [$this->event('a1', '2025-01-10T00:00:00Z'), $this->event('a2', '2025-01-10T00:00:00Z', 1.7), $this->event('b1', '2025-01-10T02:00:00Z')];

            return Http::response(['timestamp' => $at, 'data' => $data], 200, ['x-requests-last' => '10', 'x-requests-remaining' => '19990']);
        });
    }

    public function test_dry_run_prices_the_plan_and_calls_nothing(): void
    {
        Http::fake();

        $this->artisan('odds:backfill-closing', ['from' => '2025-01-01', 'to' => '2025-01-31', '--dry-run' => true, '--regions' => 'eu,us', '--markets' => 'h2h,totals'])
            ->expectsOutputToContain('2 puck-drop slots to fetch (3 games) x 40 credits = 80 credits')
            ->assertSuccessful();

        Http::assertNothingSent();
    }

    public function test_refuses_to_spend_without_a_cap(): void
    {
        Http::fake();

        $this->artisan('odds:backfill-closing', ['from' => '2025-01-01', 'to' => '2025-01-31'])->assertFailed();

        Http::assertNothingSent();
    }

    public function test_stores_only_the_slots_games_flagged_closing_with_the_snapshot_time(): void
    {
        $this->fakeSnapshots();

        $this->artisan('odds:backfill-closing', ['from' => '2025-01-01', 'to' => '2025-01-31', '--max-credits' => 100])->assertSuccessful();

        // Slot A stores a1 and a2 only (b1 starts later); slot B stores b1 only.
        $this->assertSame(['a1', 'a2', 'b1'], OddsEvent::orderBy('external_id')->pluck('external_id')->all());
        $this->assertSame(3, OddsSnapshot::count() / 2);
        $this->assertSame(OddsSnapshot::count(), OddsSnapshot::where('is_closing', true)->count());
        $a1 = OddsEvent::where('external_id', 'a1')->first();
        $this->assertEquals('2025-01-09 23:55:00', $a1->snapshots()->first()->captured_at->toDateTimeString()); // 5 min before drop
        $this->assertNotNull($a1->closing_marked_at);
        $this->assertSame(20, (int) ApiUsageLog::where('endpoint', 'odds-historical')->sum('credits_used'));
    }

    public function test_cap_stops_the_run_and_a_rerun_resumes_without_respending(): void
    {
        $this->fakeSnapshots();

        $this->artisan('odds:backfill-closing', ['from' => '2025-01-01', 'to' => '2025-01-31', '--max-credits' => 10])->assertSuccessful();
        $this->assertSame(1, DB::table('odds_backfill_slots')->count());
        Http::assertSentCount(1);

        $this->artisan('odds:backfill-closing', ['from' => '2025-01-01', 'to' => '2025-01-31', '--max-credits' => 100])->assertSuccessful();
        $this->assertSame(2, DB::table('odds_backfill_slots')->count());
        Http::assertSentCount(2); // only the missing slot was fetched

        $this->artisan('odds:backfill-closing', ['from' => '2025-01-01', 'to' => '2025-01-31', '--max-credits' => 100])->assertSuccessful();
        Http::assertSentCount(2);
    }

    public function test_a_provider_error_records_nothing_and_stops(): void
    {
        Http::fake(['*' => Http::response(['message' => 'Historical odds are not available on your plan'], 401)]);

        $this->artisan('odds:backfill-closing', ['from' => '2025-01-01', 'to' => '2025-01-31', '--max-credits' => 100])->assertFailed();

        $this->assertSame(0, DB::table('odds_backfill_slots')->count());
        $this->assertSame(0, OddsSnapshot::count());
        Http::assertSentCount(1);
    }

    public function test_a_stale_snapshot_is_not_stored_as_a_closing_line(): void
    {
        Http::fake(['*' => Http::response(['timestamp' => '2025-01-09T20:00:00Z', 'data' => [$this->event('a1', '2025-01-10T00:00:00Z')]], 200, ['x-requests-last' => '10'])]);

        $this->artisan('odds:backfill-closing', ['from' => '2025-01-10', 'to' => '2025-01-10', '--max-credits' => 10])->assertSuccessful();

        $this->assertSame(0, OddsSnapshot::count());
    }

    public function test_probe_reports_whether_pinnacle_is_present(): void
    {
        $this->fakeSnapshots();

        $this->artisan('odds:backfill-closing', ['from' => '2025-01-01', 'to' => '2025-01-31', '--probe' => true])
            ->expectsOutputToContain('Bookmakers returned: pinnacle')
            ->expectsOutputToContain('Pinnacle: PRESENT')
            ->assertSuccessful();
        Http::assertSentCount(1);
    }

    public function test_historical_spend_does_not_count_against_the_live_monthly_budget(): void
    {
        ApiUsageLog::create(['endpoint' => 'odds-historical', 'http_status' => 200, 'credits_used' => 5000, 'captured_at' => now()]);
        ApiUsageLog::create(['endpoint' => 'odds', 'http_status' => 200, 'credits_used' => 2, 'captured_at' => now()]);

        $this->assertSame(2, app(CollectionPolicy::class)->creditsUsedThisMonth(now()));
    }
}

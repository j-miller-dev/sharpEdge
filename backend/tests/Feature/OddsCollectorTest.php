<?php

namespace Tests\Feature;

use App\Models\ApiUsageLog;
use App\Models\Bookmaker;
use App\Models\OddsEvent;
use App\Models\OddsSnapshot;
use App\Odds\ClosingLineMarker;
use App\Odds\CollectionPolicy;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Http;
use Tests\TestCase;

class OddsCollectorTest extends TestCase
{
    use RefreshDatabase;

    protected function setUp(): void
    {
        parent::setUp();
        config([
            'odds.api_key' => 'test-key',
            'odds.regions' => ['us'],
            'odds.markets' => ['h2h', 'totals'],
            'odds.monthly_credit_budget' => 10,
        ]);
        $this->travelTo('2026-12-05 12:00:00');
    }

    private function payload(string $commence = '2026-12-06T00:00:00Z', float $home = 1.9): array
    {
        return [[
            'id' => 'evt1', 'sport_key' => 'icehockey_nhl',
            'commence_time' => $commence, 'home_team' => 'Toronto Maple Leafs', 'away_team' => 'Boston Bruins',
            'bookmakers' => [[
                'key' => 'pinnacle', 'title' => 'Pinnacle', 'last_update' => '2026-12-05T11:59:00Z',
                'markets' => [
                    ['key' => 'h2h', 'outcomes' => [
                        ['name' => 'Toronto Maple Leafs', 'price' => $home],
                        ['name' => 'Boston Bruins', 'price' => 2.0],
                    ]],
                    ['key' => 'totals', 'outcomes' => [
                        ['name' => 'Over', 'price' => 1.95, 'point' => 6.5],
                        ['name' => 'Under', 'price' => 1.95, 'point' => 6.5],
                    ]],
                ],
            ]],
        ]];
    }

    private function fakeApi(array $payload, int $used = 2, int $remaining = 8, int $status = 200): void
    {
        // Http::fake() appends stubs and the first match wins, so start from a fresh factory each time.
        app()->forgetInstance(\Illuminate\Http\Client\Factory::class);
        Http::clearResolvedInstance(\Illuminate\Http\Client\Factory::class);
        Http::fake(['*' => Http::response($payload, $status, [
            'x-requests-last' => (string) $used, 'x-requests-remaining' => (string) $remaining,
        ])]);
    }

    public function test_collect_stores_snapshots_and_logs_credits(): void
    {
        $this->fakeApi($this->payload());

        $this->artisan('odds:collect')->assertSuccessful();

        $this->assertSame(1, OddsEvent::count());
        $this->assertSame(1, Bookmaker::count());
        $this->assertSame(4, OddsSnapshot::count());
        $this->assertSame(6.5, (float) OddsSnapshot::where('selection', 'Over')->first()->line);

        $log = ApiUsageLog::first();
        $this->assertSame(2, $log->credits_used);
        $this->assertSame(8, $log->credits_remaining);
        $this->assertArrayNotHasKey('apiKey', $log->params);
    }

    public function test_budget_blocks_calls_even_when_forced(): void
    {
        ApiUsageLog::create(['endpoint' => 'odds', 'http_status' => 200, 'credits_used' => 9, 'captured_at' => now()->subHour()]);
        Http::fake();

        $this->artisan('odds:collect', ['--force' => true])->assertSuccessful();

        Http::assertNothingSent();
        $this->assertSame(0, OddsSnapshot::count());
    }

    public function test_failed_call_is_logged_and_stores_nothing(): void
    {
        $this->fakeApi(['message' => 'bad key'], status: 401);

        $this->artisan('odds:collect')->assertFailed();

        $this->assertSame(0, OddsSnapshot::count());
        $this->assertSame(401, ApiUsageLog::first()->http_status);
    }

    public function test_policy_waits_between_calls_but_collects_in_closing_window(): void
    {
        $policy = app(CollectionPolicy::class);

        // Nothing known, no history: discover.
        $this->assertTrue($policy->decide(now())[0]);

        // Game in 10 minutes, last call 5 minutes ago: wait. At 20 minutes ago: collect.
        OddsEvent::create(['external_id' => 'e', 'sport_key' => 'icehockey_nhl', 'home_team' => 'A', 'away_team' => 'B', 'commence_time' => now()->addMinutes(10)]);
        ApiUsageLog::create(['endpoint' => 'odds', 'http_status' => 200, 'credits_used' => 0, 'captured_at' => now()->subMinutes(5)]);
        $this->assertFalse($policy->decide(now())[0]);

        ApiUsageLog::query()->update(['captured_at' => now()->subMinutes(20)]);
        $this->assertSame([true, 'closing window'], $policy->decide(now()));
    }

    public function test_closing_marker_flags_last_pre_start_snapshot_only(): void
    {
        // Two snapshots before puck drop (price moves), one after.
        $this->fakeApi($this->payload('2026-12-05T13:00:00Z', 1.90));
        $this->artisan('odds:collect')->assertSuccessful();
        $this->travelTo('2026-12-05 12:50:00');
        $this->fakeApi($this->payload('2026-12-05T13:00:00Z', 1.80));
        $this->artisan('odds:collect', ['--force' => true])->assertSuccessful();
        $this->travelTo('2026-12-05 13:10:00');
        $this->fakeApi($this->payload('2026-12-05T13:00:00Z', 1.50));
        $this->artisan('odds:collect', ['--force' => true])->assertSuccessful();

        $flagged = app(ClosingLineMarker::class)->mark(now());

        $this->assertSame(4, $flagged);
        $closing = OddsSnapshot::where('is_closing', true)->where('selection', 'Toronto Maple Leafs')->get();
        $this->assertCount(1, $closing);
        $this->assertSame(1.8, $closing->first()->price);
        // Idempotent: running again flags nothing new.
        $this->assertSame(0, app(ClosingLineMarker::class)->mark(now()));
    }
}

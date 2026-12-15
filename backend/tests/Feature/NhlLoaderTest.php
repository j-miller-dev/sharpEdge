<?php

namespace Tests\Feature;

use App\Models\OddsEvent;
use App\Nhl\NhlLoader;
use Carbon\Carbon;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Http;
use Tests\TestCase;

class NhlLoaderTest extends TestCase
{
    use RefreshDatabase;

    private const GAME = 2026020448; // TOR (home, id 10) 1 - FLA (away, id 13) 2, decided in regulation

    protected function setUp(): void
    {
        parent::setUp();
        config(['nhl.delay_ms' => 0]);
        $this->travelTo('2026-12-05 12:00:00');
    }

    private function fixture(string $name): array
    {
        return json_decode(file_get_contents(base_path("tests/fixtures/nhl/{$name}.json")), true);
    }

    private function fakeNhl(?array $boxOverride = null): void
    {
        Http::fake([
            '*/schedule/*' => Http::response($this->fixture('schedule')),
            '*/boxscore' => Http::response($boxOverride ?? $this->fixture('boxscore')),
            '*/play-by-play' => Http::response($this->fixture('play-by-play')),
        ]);
    }

    private function loader(): NhlLoader
    {
        return app(NhlLoader::class);
    }

    public function test_schedule_loads_teams_and_games(): void
    {
        $this->fakeNhl();

        $n = $this->loader()->loadSchedule(Carbon::parse('2026-12-03'), Carbon::parse('2026-12-03'));

        $this->assertSame(2, $n);
        $this->assertSame('Toronto Maple Leafs', DB::table('teams')->where('id', 10)->value('name'));
        $game = DB::table('games')->find(self::GAME);
        $this->assertSame('OFF', $game->state);
        $this->assertSame(10, (int) $game->home_team_id);
        $this->assertNull($game->loaded_at);
    }

    public function test_two_franchises_can_share_an_abbreviation(): void
    {
        // Utah Hockey Club (2024-25) and Utah Mammoth (2025-) are different NHL team ids with the same abbrev.
        $week = $this->fixture('schedule');
        $week['gameWeek'][0]['games'] = [$week['gameWeek'][0]['games'][0]];
        $other = $week;
        $other['gameWeek'][0]['games'][0]['id'] = 2026029999;
        $other['gameWeek'][0]['games'][0]['homeTeam']['id'] = 9999; // same abbrev (TOR), different franchise id

        foreach ([$week, $other] as $payload) {
            app()->forgetInstance(\Illuminate\Http\Client\Factory::class);
            Http::clearResolvedInstance(\Illuminate\Http\Client\Factory::class);
            Http::fake(['*/schedule/*' => Http::response($payload)]);
            $this->loader()->loadSchedule(Carbon::parse('2026-12-03'), Carbon::parse('2026-12-03'));
        }

        $this->assertSame(2, DB::table('teams')->where('abbrev', 'TOR')->count());
    }

    public function test_game_load_writes_stats_goalies_and_shots(): void
    {
        $this->fakeNhl();
        $this->loader()->loadSchedule(Carbon::parse('2026-12-03'), Carbon::parse('2026-12-03'));

        $this->assertTrue($this->loader()->loadGame(self::GAME));

        $game = DB::table('games')->find(self::GAME);
        $this->assertSame([1, 2, 'REG'], [(int) $game->home_score, (int) $game->away_score, $game->decided_in]);
        $this->assertNotNull($game->loaded_at);

        $this->assertSame(2, DB::table('game_team_stats')->where('game_id', self::GAME)->count());
        $this->assertSame(29, (int) DB::table('game_team_stats')->where(['game_id' => self::GAME, 'team_id' => 10])->value('shots'));
        $this->assertGreaterThan(20, DB::table('player_game_stats')->where('game_id', self::GAME)->count());
        $this->assertSame(14 * 60 + 37, (int) DB::table('player_game_stats')->where(['game_id' => self::GAME, 'player_id' => 8476925])->value('toi_seconds'));
        $this->assertSame(1, DB::table('goalie_game_stats')->where(['game_id' => self::GAME, 'starter' => 1, 'team_id' => 10])->count());

        // 3 goals + 3 each of saves, misses and blocks in the trimmed fixture.
        $this->assertSame(['block' => 3, 'goal' => 3, 'miss' => 3, 'save' => 3], DB::table('shots')->selectRaw('outcome, count(*) c')->groupBy('outcome')->pluck('c', 'outcome')->map(fn ($c) => (int) $c)->sortKeys()->all());
        $this->assertNotNull(DB::table('raw_payloads')->where('key', 'play-by-play:'.self::GAME)->first());
    }

    public function test_blocked_shot_belongs_to_the_shooting_team_not_the_blocker(): void
    {
        $this->fakeNhl();
        $this->loader()->loadSchedule(Carbon::parse('2026-12-03'), Carbon::parse('2026-12-03'));
        $this->loader()->loadGame(self::GAME);

        $blocked = DB::table('shots')->where('outcome', 'block')->get();
        $this->assertNotEmpty($blocked);
        foreach ($blocked as $s) {
            $this->assertSame((int) DB::table('players')->find($s->shooter_id)->team_id, (int) $s->team_id);
        }
    }

    public function test_reloading_is_idempotent(): void
    {
        $this->fakeNhl();
        $this->loader()->loadSchedule(Carbon::parse('2026-12-03'), Carbon::parse('2026-12-03'));
        $this->loader()->loadGame(self::GAME);
        $before = array_map(fn ($t) => DB::table($t)->count(), ['games', 'shots', 'player_game_stats', 'goalie_game_stats', 'players', 'raw_payloads']);

        $this->loader()->loadSchedule(Carbon::parse('2026-12-03'), Carbon::parse('2026-12-03'));
        $this->loader()->loadGame(self::GAME);

        $after = array_map(fn ($t) => DB::table($t)->count(), ['games', 'shots', 'player_game_stats', 'goalie_game_stats', 'players', 'raw_payloads']);
        $this->assertSame($before, $after);
    }

    public function test_unfinished_game_is_not_loaded(): void
    {
        $box = $this->fixture('boxscore');
        $box['gameState'] = 'LIVE';
        $this->fakeNhl($box);

        $this->assertFalse($this->loader()->loadGame(self::GAME));
        $this->assertSame(0, DB::table('shots')->count());
    }

    public function test_pending_games_excludes_loaded_and_future_games(): void
    {
        $this->fakeNhl();
        $this->loader()->loadSchedule(Carbon::parse('2026-12-03'), Carbon::parse('2026-12-03'));
        DB::table('games')->where('id', '!=', self::GAME)->update(['starts_at' => now()->addDay()]);

        $this->assertSame([self::GAME], $this->loader()->pendingGameIds());
        $this->loader()->loadGame(self::GAME);
        $this->assertSame([], $this->loader()->pendingGameIds());
    }

    public function test_pending_games_can_be_limited_to_a_date_range(): void
    {
        $this->fakeNhl();
        $this->loader()->loadSchedule(Carbon::parse('2026-12-03'), Carbon::parse('2026-12-03'));
        DB::table('games')->where('id', self::GAME)->update(['starts_at' => '2026-12-01 00:00:00']);
        DB::table('games')->where('id', '!=', self::GAME)->update(['starts_at' => '2026-11-01 00:00:00']);

        $this->assertSame([self::GAME], $this->loader()->pendingGameIds(50, Carbon::parse('2026-11-20')));
        $this->assertSame([], $this->loader()->pendingGameIds(50, Carbon::parse('2026-12-02')));
        $this->assertNotContains(self::GAME, $this->loader()->pendingGameIds(50, null, Carbon::parse('2026-11-30')));
    }

    public function test_odds_events_link_to_games_by_team_name_and_time(): void
    {
        $this->fakeNhl();
        $this->loader()->loadSchedule(Carbon::parse('2026-12-03'), Carbon::parse('2026-12-03'));
        $mk = fn ($id, $home, $away, $at) => OddsEvent::create(['external_id' => $id, 'sport_key' => 'icehockey_nhl', 'home_team' => $home, 'away_team' => $away, 'commence_time' => $at]);
        $hit = $mk('a', 'Toronto Maple Leafs', 'Florida Panthers', '2026-12-04T00:00:00Z');
        $miss = $mk('b', 'Toronto Maple Leafs', 'Florida Panthers', '2026-12-10T00:00:00Z');

        $this->assertSame(1, $this->loader()->linkOddsEvents());
        $this->assertSame(self::GAME, (int) $hit->fresh()->game_id);
        $this->assertNull($miss->fresh()->game_id);
    }
}

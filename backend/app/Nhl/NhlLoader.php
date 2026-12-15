<?php

namespace App\Nhl;

use App\Models\OddsEvent;
use Carbon\Carbon;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Str;

/** Loads NHL schedule and finished games into normalised tables. Every load is idempotent. */
class NhlLoader
{
    private const FINISHED = ['OFF', 'FINAL'];

    private const OUTCOME = ['goal' => 'goal', 'shot-on-goal' => 'save', 'missed-shot' => 'miss', 'blocked-shot' => 'block'];

    public function __construct(private NhlApiClient $api) {}

    /** @return int games upserted from schedule weeks covering [from, to] */
    public function loadSchedule(Carbon $from, Carbon $to): int
    {
        $count = 0;
        $date = $from->copy()->startOfDay();

        while ($date <= $to) {
            $week = $this->api->schedule($date->toDateString());
            $days = $week['gameWeek'] ?? [];

            foreach ($days as $day) {
                foreach ($day['games'] ?? [] as $g) {
                    if (in_array($g['gameType'], config('nhl.game_types'), true)) {
                        $this->upsertScheduledGame($g);
                        $count++;
                    }
                }
            }

            // The API returns a week at a time; jump to the day after its last day.
            $last = $days ? Carbon::parse(end($days)['date']) : $date->copy()->addDays(6);
            $date = $last->addDay();
        }

        return $count;
    }

    /** Load box score and play-by-play for one finished game. Returns false if not finished. */
    public function loadGame(int $gameId): bool
    {
        $box = $this->api->boxscore($gameId);
        if (! in_array($box['gameState'], self::FINISHED, true)) {
            return false;
        }
        $pbp = $this->api->playByPlay($gameId);
        $now = now();

        DB::transaction(function () use ($gameId, $box, $pbp, $now) {
            foreach (['boxscore' => $box, 'play-by-play' => $pbp] as $kind => $payload) {
                DB::table('raw_payloads')->upsert(
                    [['source' => 'nhl', 'key' => "{$kind}:{$gameId}", 'payload' => json_encode($payload), 'fetched_at' => $now]],
                    ['source', 'key'], ['payload', 'fetched_at'],
                );
            }

            $roster = $this->loadPlayers($pbp, $now);

            DB::table('games')->where('id', $gameId)->update([
                'state' => $box['gameState'],
                'home_score' => $box['homeTeam']['score'],
                'away_score' => $box['awayTeam']['score'],
                'decided_in' => $box['gameOutcome']['lastPeriodType'] ?? null,
                'loaded_at' => $now,
                'updated_at' => $now,
            ]);

            $this->loadTeamAndPlayerStats($gameId, $box);
            $this->loadShots($gameId, $pbp, $roster);
        });

        return true;
    }

    /** Games that should be finished but have no detail yet, oldest first, optionally within [from, to]. */
    public function pendingGameIds(int $limit = 50, ?Carbon $from = null, ?Carbon $to = null): array
    {
        return DB::table('games')->whereNull('loaded_at')->where('starts_at', '<', now()->subHours(2))
            ->when($from, fn ($q) => $q->where('starts_at', '>=', $from->copy()->startOfDay()))
            ->when($to, fn ($q) => $q->where('starts_at', '<=', $to->copy()->endOfDay()))
            ->orderBy('starts_at')->limit($limit)->pluck('id')->all();
    }

    /** Link odds events to NHL games by team name and start time (within 12 h). Returns links made. */
    public function linkOddsEvents(): int
    {
        $teams = DB::table('teams')->get(['id', 'name'])->mapWithKeys(fn ($t) => [$this->norm($t->name) => $t->id]);
        $linked = 0;

        OddsEvent::whereNull('game_id')->each(function (OddsEvent $e) use ($teams, &$linked) {
            $home = $teams[$this->norm($e->home_team)] ?? null;
            $away = $teams[$this->norm($e->away_team)] ?? null;
            if (! $home || ! $away) {
                return;
            }
            $game = DB::table('games')->where('home_team_id', $home)->where('away_team_id', $away)
                ->whereBetween('starts_at', [$e->commence_time->copy()->subHours(12), $e->commence_time->copy()->addHours(12)])
                ->first();
            if ($game) {
                $e->update(['game_id' => $game->id]);
                $linked++;
            }
        });

        return $linked;
    }

    private function upsertScheduledGame(array $g): void
    {
        $now = now();
        foreach (['homeTeam', 'awayTeam'] as $side) {
            $t = $g[$side];
            $place = $t['placeName']['default'];
            $common = $t['commonName']['default'];
            DB::table('teams')->upsert(
                [['id' => $t['id'], 'abbrev' => $t['abbrev'], 'place_name' => $place, 'common_name' => $common,
                    'name' => "{$place} {$common}", 'created_at' => $now, 'updated_at' => $now]],
                ['id'], ['abbrev', 'place_name', 'common_name', 'name', 'updated_at'],
            );
        }

        // Scores and state are refreshed here; decided_in and loaded_at belong to loadGame().
        DB::table('games')->upsert(
            [[
                'id' => $g['id'], 'season' => $g['season'], 'game_type' => $g['gameType'],
                'starts_at' => Carbon::parse($g['startTimeUTC']), 'state' => $g['gameState'],
                'home_team_id' => $g['homeTeam']['id'], 'away_team_id' => $g['awayTeam']['id'],
                'home_score' => $g['homeTeam']['score'] ?? null, 'away_score' => $g['awayTeam']['score'] ?? null,
                'venue' => $g['venue']['default'] ?? null, 'created_at' => $now, 'updated_at' => $now,
            ]],
            ['id'], ['season', 'game_type', 'starts_at', 'state', 'home_score', 'away_score', 'venue', 'updated_at'],
        );
    }

    /** @return array<int, int> player id => team id */
    private function loadPlayers(array $pbp, $now): array
    {
        $rows = [];
        $roster = [];
        foreach ($pbp['rosterSpots'] ?? [] as $r) {
            $roster[$r['playerId']] = $r['teamId'];
            $rows[] = [
                'id' => $r['playerId'], 'first_name' => $r['firstName']['default'], 'last_name' => $r['lastName']['default'],
                'position' => $r['positionCode'] ?? null, 'team_id' => $r['teamId'], 'created_at' => $now, 'updated_at' => $now,
            ];
        }
        DB::table('players')->upsert($rows, ['id'], ['first_name', 'last_name', 'position', 'team_id', 'updated_at']);

        return $roster;
    }

    private function loadTeamAndPlayerStats(int $gameId, array $box): void
    {
        $teamRows = $playerRows = $goalieRows = [];

        foreach (['homeTeam' => true, 'awayTeam' => false] as $side => $isHome) {
            $team = $box[$side];
            $teamRows[] = ['game_id' => $gameId, 'team_id' => $team['id'], 'is_home' => $isHome, 'goals' => $team['score'], 'shots' => $team['sog']];

            $stats = $box['playerByGameStats'][$side];
            foreach (array_merge($stats['forwards'] ?? [], $stats['defense'] ?? []) as $p) {
                $playerRows[] = [
                    'game_id' => $gameId, 'player_id' => $p['playerId'], 'team_id' => $team['id'], 'position' => $p['position'] ?? null,
                    'toi_seconds' => $this->seconds($p['toi']), 'goals' => $p['goals'], 'assists' => $p['assists'], 'points' => $p['points'],
                    'shots' => $p['sog'], 'hits' => $p['hits'] ?? 0, 'blocks' => $p['blockedShots'] ?? 0, 'pim' => $p['pim'] ?? 0,
                    'pp_goals' => $p['powerPlayGoals'] ?? 0, 'shifts' => $p['shifts'] ?? 0,
                ];
            }
            foreach ($stats['goalies'] ?? [] as $p) {
                $goalieRows[] = [
                    'game_id' => $gameId, 'player_id' => $p['playerId'], 'team_id' => $team['id'], 'toi_seconds' => $this->seconds($p['toi']),
                    'starter' => (bool) ($p['starter'] ?? false), 'shots_against' => $p['shotsAgainst'] ?? 0,
                    'saves' => $p['saves'] ?? 0, 'goals_against' => $p['goalsAgainst'] ?? 0,
                ];
            }
        }

        DB::table('game_team_stats')->upsert($teamRows, ['game_id', 'team_id'], ['is_home', 'goals', 'shots']);
        DB::table('player_game_stats')->upsert($playerRows, ['game_id', 'player_id'],
            ['team_id', 'position', 'toi_seconds', 'goals', 'assists', 'points', 'shots', 'hits', 'blocks', 'pim', 'pp_goals', 'shifts']);
        DB::table('goalie_game_stats')->upsert($goalieRows, ['game_id', 'player_id'],
            ['team_id', 'toi_seconds', 'starter', 'shots_against', 'saves', 'goals_against']);
    }

    private function loadShots(int $gameId, array $pbp, array $roster): void
    {
        $rows = [];
        foreach ($pbp['plays'] ?? [] as $play) {
            $outcome = self::OUTCOME[$play['typeDescKey']] ?? null;
            if (! $outcome) {
                continue;
            }
            $d = $play['details'] ?? [];
            $shooter = $d['scoringPlayerId'] ?? $d['shootingPlayerId'] ?? null;

            $rows[] = [
                'game_id' => $gameId, 'event_id' => $play['eventId'],
                'period' => $play['periodDescriptor']['number'], 'period_type' => $play['periodDescriptor']['periodType'],
                'seconds_into_period' => $this->seconds($play['timeInPeriod']),
                // eventOwnerTeamId is the shooting team for every shot type, blocked shots included.
                'team_id' => $d['eventOwnerTeamId'] ?? ($shooter ? ($roster[$shooter] ?? null) : null),
                'shooter_id' => $shooter, 'goalie_id' => $d['goalieInNetId'] ?? null,
                'x' => $d['xCoord'] ?? null, 'y' => $d['yCoord'] ?? null, 'zone' => $d['zoneCode'] ?? null,
                'shot_type' => $d['shotType'] ?? null, 'outcome' => $outcome,
                'situation_code' => $play['situationCode'] ?? null, 'home_defending_side' => $play['homeTeamDefendingSide'] ?? null,
            ];
        }

        foreach (array_chunk($rows, 300) as $chunk) {
            DB::table('shots')->upsert($chunk, ['game_id', 'event_id'],
                ['period', 'period_type', 'seconds_into_period', 'team_id', 'shooter_id', 'goalie_id', 'x', 'y', 'zone', 'shot_type', 'outcome', 'situation_code', 'home_defending_side']);
        }
    }

    private function seconds(?string $mmss): int
    {
        if (! $mmss || ! str_contains($mmss, ':')) {
            return 0;
        }
        [$m, $s] = explode(':', $mmss);

        return ((int) $m) * 60 + (int) $s;
    }

    private function norm(string $name): string
    {
        return Str::lower(Str::ascii($name));
    }
}

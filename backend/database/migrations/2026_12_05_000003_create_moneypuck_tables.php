<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

// Written by the Python loader (python/src/sharpedge/moneypuck). Data: MoneyPuck.com.
return new class extends Migration
{
    public function up(): void
    {
        // One row per unblocked shot attempt with MoneyPuck's xG. `season` is the start year (2026 = 2026-27).
        Schema::create('mp_shots', function (Blueprint $t) {
            $t->unsignedBigInteger('nhl_game_id');   // season * 1_000_000 + MoneyPuck's short game_id
            $t->unsignedInteger('shot_id');
            $t->unsignedSmallInteger('season');
            $t->boolean('is_playoff');
            $t->unsignedTinyInteger('period');
            $t->unsignedSmallInteger('game_seconds');
            $t->string('event', 5);                    // SHOT, MISS, GOAL
            $t->boolean('goal');
            $t->boolean('on_goal');
            $t->double('xg')->nullable();
            $t->string('shooting_team', 3);
            $t->boolean('is_home_team');
            $t->string('home_team', 3);
            $t->string('away_team', 3);
            $t->unsignedBigInteger('shooter_id')->nullable();
            $t->unsignedBigInteger('goalie_id')->nullable();
            $t->string('shot_type', 5)->nullable();
            $t->smallInteger('x')->nullable();
            $t->smallInteger('y')->nullable();
            $t->float('distance')->nullable();
            $t->float('angle')->nullable();
            $t->boolean('rebound');
            $t->boolean('rush');
            $t->boolean('empty_net');
            $t->unsignedTinyInteger('home_skaters');
            $t->unsignedTinyInteger('away_skaters');
            $t->unsignedTinyInteger('home_goals');     // score before the shot
            $t->unsignedTinyInteger('away_goals');
            $t->float('seconds_since_last_event')->nullable();
            $t->string('last_event', 24)->nullable();
            $t->primary(['nhl_game_id', 'shot_id']);
            $t->index('season');
            // Join to our NHL shots on (game, shooter, game clock second); not unique: two shots by one player in a second can collide.
            $t->index(['nhl_game_id', 'shooter_id', 'game_seconds']);
        });

        // One row per team, game and situation (all, 5on5, 5on4, 4on5, other).
        Schema::create('mp_team_games', function (Blueprint $t) {
            $t->unsignedBigInteger('nhl_game_id');
            $t->string('team', 3);
            $t->string('situation', 5);
            $t->unsignedSmallInteger('season');
            $t->date('game_date');
            $t->boolean('is_home');
            $t->string('opponent', 3);
            $t->boolean('is_playoff');
            $t->float('ice_time');
            $t->double('xg_for')->nullable();
            $t->double('xg_against')->nullable();
            $t->double('score_venue_adj_xg_for')->nullable();
            $t->double('score_venue_adj_xg_against')->nullable();
            $t->double('flurry_score_venue_adj_xg_for')->nullable();
            $t->double('flurry_score_venue_adj_xg_against')->nullable();
            $t->unsignedTinyInteger('goals_for');
            $t->unsignedTinyInteger('goals_against');
            $t->unsignedSmallInteger('shot_attempts_for');
            $t->unsignedSmallInteger('shot_attempts_against');
            $t->unsignedSmallInteger('shots_on_goal_for');
            $t->unsignedSmallInteger('shots_on_goal_against');
            $t->double('high_danger_xg_for')->nullable();
            $t->double('high_danger_xg_against')->nullable();
            $t->unsignedSmallInteger('high_danger_shots_for');
            $t->unsignedSmallInteger('high_danger_shots_against');
            $t->unsignedTinyInteger('penalties_for');
            $t->unsignedTinyInteger('penalties_against');
            $t->unsignedSmallInteger('faceoffs_won_for');
            $t->unsignedSmallInteger('faceoffs_won_against');
            $t->unsignedSmallInteger('hits_for');
            $t->unsignedSmallInteger('hits_against');
            $t->unsignedSmallInteger('takeaways_for');
            $t->unsignedSmallInteger('takeaways_against');
            $t->unsignedSmallInteger('giveaways_for');
            $t->unsignedSmallInteger('giveaways_against');
            $t->primary(['nhl_game_id', 'team', 'situation']);
            $t->index(['season', 'team']);
        });

        // Conditional-download bookkeeping, so reruns only fetch files that changed.
        Schema::create('mp_downloads', function (Blueprint $t) {
            $t->string('url')->primary();
            $t->string('last_modified')->nullable();
            $t->string('etag')->nullable();
            $t->unsignedBigInteger('bytes')->nullable();
            $t->unsignedInteger('rows')->nullable();
            $t->timestamp('loaded_at');
        });
    }

    public function down(): void
    {
        foreach (['mp_downloads', 'mp_team_games', 'mp_shots'] as $table) {
            Schema::dropIfExists($table);
        }
    }
};

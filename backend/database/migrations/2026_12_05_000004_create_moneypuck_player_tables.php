<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

// Regular-season player summaries from MoneyPuck.com, by situation (all, 5on5, 5on4, 4on5, other).
// One row per player, season, team and situation; traded players have a row per team.
return new class extends Migration
{
    public function up(): void
    {
        Schema::create('mp_skater_seasons', function (Blueprint $t) {
            $t->unsignedBigInteger('player_id');
            $t->unsignedSmallInteger('season');
            $t->string('team', 3);
            $t->string('situation', 5);
            $t->string('name');
            $t->string('position', 1);
            $t->unsignedSmallInteger('games_played');
            $t->float('ice_time');                       // seconds
            $t->unsignedSmallInteger('shifts');
            $t->float('game_score')->nullable();
            $t->double('ixg')->nullable();                // individual xG
            $t->double('goals');
            $t->double('primary_assists');
            $t->double('secondary_assists');
            $t->double('points');
            $t->double('shots_on_goal');
            $t->double('shot_attempts');
            $t->double('hits');
            $t->double('takeaways');
            $t->double('giveaways');
            $t->double('penalties');
            $t->double('high_danger_shots');
            $t->double('high_danger_xg');
            $t->double('on_ice_xg_for');
            $t->double('on_ice_xg_against');
            $t->double('on_ice_goals_for');
            $t->double('on_ice_goals_against');
            $t->double('on_ice_shot_attempts_for');
            $t->double('on_ice_shot_attempts_against');
            $t->primary(['player_id', 'season', 'team', 'situation']);
            $t->index(['season', 'team']);
        });

        Schema::create('mp_goalie_seasons', function (Blueprint $t) {
            $t->unsignedBigInteger('player_id');
            $t->unsignedSmallInteger('season');
            $t->string('team', 3);
            $t->string('situation', 5);
            $t->string('name');
            $t->unsignedSmallInteger('games_played');
            $t->float('ice_time');
            $t->double('xg_against');                     // goals saved above expected = xg_against - goals_against
            $t->double('goals_against');
            $t->double('shots_on_goal_against');
            $t->double('low_danger_shots');
            $t->double('medium_danger_shots');
            $t->double('high_danger_shots');
            $t->double('low_danger_xg');
            $t->double('medium_danger_xg');
            $t->double('high_danger_xg');
            $t->double('low_danger_goals');
            $t->double('medium_danger_goals');
            $t->double('high_danger_goals');
            $t->primary(['player_id', 'season', 'team', 'situation']);
            $t->index(['season', 'team']);
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('mp_goalie_seasons');
        Schema::dropIfExists('mp_skater_seasons');
    }
};

<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        // NHL ids are used as primary keys so loads are idempotent.
        Schema::create('teams', function (Blueprint $t) {
            $t->unsignedInteger('id')->primary();
            $t->string('abbrev', 5)->index(); // not unique: franchises reuse abbreviations (UTA, WPG)
            $t->string('place_name');
            $t->string('common_name');
            $t->string('name');
            $t->timestamps();
        });

        Schema::create('players', function (Blueprint $t) {
            $t->unsignedBigInteger('id')->primary();
            $t->string('first_name');
            $t->string('last_name');
            $t->string('position', 2)->nullable();
            $t->unsignedInteger('team_id')->nullable()->index();
            $t->timestamps();
        });

        Schema::create('games', function (Blueprint $t) {
            $t->unsignedBigInteger('id')->primary();
            $t->unsignedInteger('season')->index();
            $t->unsignedTinyInteger('game_type');
            $t->timestamp('starts_at')->index();
            $t->string('state', 10);
            $t->unsignedInteger('home_team_id')->index();
            $t->unsignedInteger('away_team_id')->index();
            $t->unsignedTinyInteger('home_score')->nullable();
            $t->unsignedTinyInteger('away_score')->nullable();
            $t->string('decided_in', 3)->nullable(); // REG, OT, SO
            $t->string('venue')->nullable();
            $t->timestamp('loaded_at')->nullable();
            $t->timestamps();
        });

        Schema::create('game_team_stats', function (Blueprint $t) {
            $t->unsignedBigInteger('game_id');
            $t->unsignedInteger('team_id');
            $t->boolean('is_home');
            $t->unsignedTinyInteger('goals');
            $t->unsignedSmallInteger('shots');
            $t->primary(['game_id', 'team_id']);
        });

        Schema::create('player_game_stats', function (Blueprint $t) {
            $t->unsignedBigInteger('game_id');
            $t->unsignedBigInteger('player_id');
            $t->unsignedInteger('team_id');
            $t->string('position', 2)->nullable();
            $t->unsignedSmallInteger('toi_seconds');
            $t->unsignedTinyInteger('goals');
            $t->unsignedTinyInteger('assists');
            $t->unsignedTinyInteger('points');
            $t->unsignedTinyInteger('shots');
            $t->unsignedTinyInteger('hits')->default(0);
            $t->unsignedTinyInteger('blocks')->default(0);
            $t->unsignedTinyInteger('pim')->default(0);
            $t->unsignedTinyInteger('pp_goals')->default(0);
            $t->unsignedTinyInteger('shifts')->default(0);
            $t->primary(['game_id', 'player_id']);
            $t->index('player_id');
        });

        Schema::create('goalie_game_stats', function (Blueprint $t) {
            $t->unsignedBigInteger('game_id');
            $t->unsignedBigInteger('player_id');
            $t->unsignedInteger('team_id');
            $t->unsignedSmallInteger('toi_seconds');
            $t->boolean('starter');
            $t->unsignedSmallInteger('shots_against');
            $t->unsignedSmallInteger('saves');
            $t->unsignedTinyInteger('goals_against');
            $t->primary(['game_id', 'player_id']);
            $t->index('player_id');
        });

        // One row per shot attempt: goal, save, miss or block. xg is filled by the Python xG model later.
        Schema::create('shots', function (Blueprint $t) {
            $t->id();
            $t->unsignedBigInteger('game_id');
            $t->unsignedInteger('event_id');
            $t->unsignedTinyInteger('period');
            $t->string('period_type', 3);
            $t->unsignedSmallInteger('seconds_into_period');
            $t->unsignedInteger('team_id');            // shooting team
            $t->unsignedBigInteger('shooter_id')->nullable();
            $t->unsignedBigInteger('goalie_id')->nullable();
            $t->smallInteger('x')->nullable();
            $t->smallInteger('y')->nullable();
            $t->string('zone', 1)->nullable();
            $t->string('shot_type', 20)->nullable();
            $t->string('outcome', 5);                  // goal, save, miss, block
            $t->string('situation_code', 4)->nullable(); // away goalie, away skaters, home skaters, home goalie
            $t->string('home_defending_side', 5)->nullable();
            $t->float('xg')->nullable();
            $t->unique(['game_id', 'event_id']);
            $t->index('shooter_id');
        });

        // Raw API responses, so every derived row can be reproduced.
        Schema::create('raw_payloads', function (Blueprint $t) {
            $t->id();
            $t->string('source');
            $t->string('key');
            $t->jsonb('payload');
            $t->timestamp('fetched_at');
            $t->unique(['source', 'key']);
        });

        Schema::table('odds_events', function (Blueprint $t) {
            $t->unsignedBigInteger('game_id')->nullable()->index();
        });
    }

    public function down(): void
    {
        Schema::table('odds_events', fn (Blueprint $t) => $t->dropColumn('game_id'));
        foreach (['raw_payloads', 'shots', 'goalie_game_stats', 'player_game_stats', 'game_team_stats', 'games', 'players', 'teams'] as $table) {
            Schema::dropIfExists($table);
        }
    }
};

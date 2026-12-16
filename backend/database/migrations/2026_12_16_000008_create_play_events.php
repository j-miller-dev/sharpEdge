<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

// Every play-by-play event (not just shots), flattened from raw_payloads by `sharpedge pbp-extract`.
// Used for last-event features (rush, rebound, giveaway/takeaway/faceoff context) and score state.
return new class extends Migration {
    public function up(): void
    {
        Schema::create('play_events', function (Blueprint $t) {
            $t->unsignedBigInteger('game_id');
            $t->integer('event_id');
            $t->integer('sort_order');
            $t->smallInteger('period');
            $t->smallInteger('seconds_into_period');
            $t->string('type', 24);
            $t->integer('team_id')->nullable();     // event owner
            $t->smallInteger('x')->nullable();
            $t->smallInteger('y')->nullable();
            $t->string('zone', 1)->nullable();      // from the owner's point of view
            $t->string('situation_code', 4)->nullable();
            $t->string('home_defending_side', 5)->nullable();
            $t->primary(['game_id', 'event_id']);
            $t->index(['game_id', 'sort_order']);
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('play_events');
    }
};

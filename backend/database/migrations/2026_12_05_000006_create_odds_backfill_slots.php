<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        // One row per (puck-drop time, regions, markets) already fetched, so a backfill can resume without re-spending credits.
        Schema::create('odds_backfill_slots', function (Blueprint $t) {
            $t->timestamp('slot_time');
            $t->string('regions');
            $t->string('markets');
            $t->timestamp('snapshot_time')->nullable();   // timestamp of the snapshot the provider returned
            $t->unsignedSmallInteger('events_stored')->default(0);
            $t->unsignedInteger('credits_used')->nullable();
            $t->timestamp('fetched_at');
            $t->primary(['slot_time', 'regions', 'markets']);
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('odds_backfill_slots');
    }
};

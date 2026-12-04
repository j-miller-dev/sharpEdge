<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        // Events are keyed by the odds provider's id. A later phase maps them to NHL games.
        Schema::create('odds_events', function (Blueprint $t) {
            $t->id();
            $t->string('external_id')->unique();
            $t->string('sport_key');
            $t->string('home_team');
            $t->string('away_team');
            $t->timestamp('commence_time')->index();
            $t->timestamp('closing_marked_at')->nullable();
            $t->timestamps();
        });

        Schema::create('bookmakers', function (Blueprint $t) {
            $t->id();
            $t->string('key')->unique();
            $t->string('title');
            $t->string('first_seen_region')->nullable();
            $t->timestamps();
        });

        Schema::create('odds_snapshots', function (Blueprint $t) {
            $t->id();
            $t->foreignId('odds_event_id')->constrained()->cascadeOnDelete();
            $t->foreignId('bookmaker_id')->constrained();
            $t->string('market');
            $t->string('selection');
            $t->decimal('line', 6, 2)->nullable();
            $t->decimal('price', 8, 3);
            $t->timestamp('bookmaker_updated_at')->nullable();
            $t->timestamp('captured_at');
            $t->boolean('is_closing')->default(false);
            $t->index(['odds_event_id', 'captured_at']);
            $t->index(['odds_event_id', 'bookmaker_id', 'market', 'selection', 'line'], 'odds_snapshots_series_idx');
        });

        Schema::create('api_usage_logs', function (Blueprint $t) {
            $t->id();
            $t->string('endpoint');
            $t->json('params')->nullable();
            $t->unsignedSmallInteger('http_status')->nullable();
            $t->unsignedInteger('credits_used')->nullable();       // cost of this call
            $t->unsignedInteger('credits_remaining')->nullable();  // provider's own counter
            $t->string('note')->nullable();
            $t->timestamp('captured_at')->index();
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('api_usage_logs');
        Schema::dropIfExists('odds_snapshots');
        Schema::dropIfExists('bookmakers');
        Schema::dropIfExists('odds_events');
    }
};

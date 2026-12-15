<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        // Fitted variance parameters for the prop simulator, one row per stat and fit. The latest row per stat is used by `sharpedge props`.
        Schema::create('prop_calibrations', function (Blueprint $t) {
            $t->id();
            $t->string('stat');                       // shots, goals, assists, points
            $t->jsonb('params');                      // toi_cv, dispersion, game_sd, team_sd (+ intervals)
            $t->jsonb('estimator');                   // rate estimator settings the parameters are valid for
            $t->date('trained_from');
            $t->date('trained_through');
            $t->unsignedInteger('n_rows');
            $t->jsonb('evaluation')->nullable();      // out-of-sample scores
            $t->timestamp('created_at')->useCurrent();
            $t->index(['stat', 'created_at']);
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('prop_calibrations');
    }
};

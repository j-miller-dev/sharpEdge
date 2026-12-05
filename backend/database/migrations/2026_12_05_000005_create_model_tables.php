<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        // Every backtest is reproducible from: code version, params, data cut-off and the seed.
        Schema::create('model_versions', function (Blueprint $t) {
            $t->id();
            $t->string('name');
            $t->string('git_sha', 40)->nullable();
            $t->jsonb('params');
            $t->date('trained_through')->nullable();
            $t->timestamp('created_at')->useCurrent();
        });

        Schema::create('evaluations', function (Blueprint $t) {
            $t->id();
            $t->foreignId('model_version_id')->constrained('model_versions')->cascadeOnDelete();
            $t->string('split');                          // tune, validate, holdout, live
            $t->date('window_start');
            $t->date('window_end');
            $t->unsignedInteger('n_games');
            $t->double('brier');
            $t->double('log_loss');
            $t->double('baseline_brier');                 // constant home-win rate from training data
            $t->double('baseline_log_loss');
            $t->double('market_brier')->nullable();       // filled once historical closing odds exist
            $t->double('market_log_loss')->nullable();
            $t->double('mean_clv')->nullable();
            $t->jsonb('calibration')->nullable();         // reliability bins
            $t->timestamp('created_at')->useCurrent();
            $t->index(['model_version_id', 'split']);
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('evaluations');
        Schema::dropIfExists('model_versions');
    }
};

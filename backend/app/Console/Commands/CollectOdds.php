<?php

namespace App\Console\Commands;

use App\Models\ApiUsageLog;
use App\Odds\CollectionPolicy;
use App\Odds\OddsApiClient;
use App\Odds\SnapshotRecorder;
use Illuminate\Console\Command;

class CollectOdds extends Command
{
    protected $signature = 'odds:collect {--force : Ignore the collection policy (the monthly budget still applies)}';

    protected $description = 'Take one odds snapshot if the collection policy and credit budget allow it';

    public function handle(OddsApiClient $client, SnapshotRecorder $recorder, CollectionPolicy $policy): int
    {
        $now = now();
        [$go, $reason] = $policy->decide($now);

        if (! $go && $this->option('force') && ! str_starts_with($reason, 'monthly budget')) {
            $go = true;
            $reason = 'forced';
        }

        if (! $go) {
            $this->line("Skipped: {$reason}");

            return self::SUCCESS;
        }

        $result = $client->fetchOdds();
        $ok = $result['status'] === 200;
        $written = $ok ? $recorder->record($result['events'], $now, $result['params']['regions']) : 0;

        ApiUsageLog::create([
            'endpoint' => 'odds',
            'params' => $result['params'],
            'http_status' => $result['status'],
            'credits_used' => $result['credits_used'] ?? ($ok ? $client->estimateCost() : 0),
            'credits_remaining' => $result['credits_remaining'],
            'note' => $ok ? "{$reason}: ".count($result['events']).' events, '.$written.' rows' : "{$reason}: failed",
            'captured_at' => $now,
        ]);

        if (! $ok) {
            $this->error("Odds API returned HTTP {$result['status']}");

            return self::FAILURE;
        }

        $this->info("Stored {$written} rows for ".count($result['events'])." events ({$reason}); credits remaining: ".($result['credits_remaining'] ?? 'unknown'));

        return self::SUCCESS;
    }
}

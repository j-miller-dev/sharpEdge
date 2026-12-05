<?php

namespace App\Nhl;

use Illuminate\Support\Facades\Http;
use RuntimeException;

/** Thin wrapper over the unofficial NHL web API (api-web.nhle.com/v1). */
class NhlApiClient
{
    /** One week of games starting at (or containing) the date. */
    public function schedule(string $date): array
    {
        return $this->get("schedule/{$date}");
    }

    public function boxscore(int $gameId): array
    {
        return $this->get("gamecenter/{$gameId}/boxscore");
    }

    public function playByPlay(int $gameId): array
    {
        return $this->get("gamecenter/{$gameId}/play-by-play");
    }

    private function get(string $path): array
    {
        if ($delay = config('nhl.delay_ms')) {
            usleep($delay * 1000);
        }

        $response = Http::baseUrl(config('nhl.base_url'))->timeout(30)->retry(3, 1000, throw: false)->get($path);

        if (! $response->successful()) {
            throw new RuntimeException("NHL API {$path} returned HTTP {$response->status()}");
        }

        return $response->json();
    }
}

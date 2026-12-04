<?php

namespace App\Odds;

use Illuminate\Support\Facades\Http;
use RuntimeException;

/** Thin wrapper over The Odds API v4 /sports/{sport}/odds. */
class OddsApiClient
{
    /** Credits a call costs: markets x regions. */
    public function estimateCost(): int
    {
        return max(1, count(config('odds.markets')) * count(config('odds.regions')));
    }

    /**
     * @return array{events: array<int, array>, credits_used: ?int, credits_remaining: ?int, status: int, params: array}
     */
    public function fetchOdds(): array
    {
        $key = config('odds.api_key');
        if (! $key) {
            throw new RuntimeException('ODDS_API_KEY is not set.');
        }

        $params = [
            'regions' => implode(',', config('odds.regions')),
            'markets' => implode(',', config('odds.markets')),
            'oddsFormat' => 'decimal',
            'dateFormat' => 'iso',
        ];

        $response = Http::baseUrl(config('odds.base_url'))
            ->timeout(20)
            ->retry(2, 500, throw: false)
            ->get('sports/'.config('odds.sport').'/odds', $params + ['apiKey' => $key]);

        $header = fn (string $name) => $response->header($name) !== '' ? (int) $response->header($name) : null;

        return [
            'events' => $response->successful() ? ($response->json() ?? []) : [],
            'credits_used' => $header('x-requests-last'),
            'credits_remaining' => $header('x-requests-remaining'),
            'status' => $response->status(),
            'params' => $params, // apiKey deliberately excluded from logs
        ];
    }
}

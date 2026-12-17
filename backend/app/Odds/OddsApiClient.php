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
            ->retry(2, 500, $this->shouldRetry(...), throw: false)
            ->get('sports/'.config('odds.sport').'/odds', $this->withKey($params, $key));

        $header = fn (string $name) => $response->header($name) !== '' ? (int) $response->header($name) : null;

        return [
            'events' => $response->successful() ? ($response->json() ?? []) : [],
            'credits_used' => $header('x-requests-last'),
            'credits_remaining' => $header('x-requests-remaining'),
            'status' => $response->status(),
            'params' => $params, // apiKey deliberately excluded from logs
        ];
    }

    /**
     * Historical snapshot: the provider returns the closest snapshot at or before $at.
     * Costs 10 credits per region per market. Paid plans only.
     *
     * @return array{snapshot_time: ?string, events: array<int, array>, credits_used: ?int, credits_remaining: ?int, status: int, message: ?string, params: array}
     */
    public function fetchHistoricalOdds(\Carbon\CarbonInterface $at, array $regions, array $markets): array
    {
        $key = config('odds.api_key');
        if (! $key) {
            throw new RuntimeException('ODDS_API_KEY is not set.');
        }

        $params = [
            'regions' => implode(',', $regions),
            'markets' => implode(',', $markets),
            'oddsFormat' => 'decimal',
            'dateFormat' => 'iso',
            'date' => $at->copy()->utc()->format('Y-m-d\TH:i:s\Z'),
        ];

        $response = Http::baseUrl(config('odds.base_url'))
            ->timeout(30)
            ->retry(2, 500, $this->shouldRetry(...), throw: false)
            ->get('historical/sports/'.config('odds.sport').'/odds', $this->withKey($params, $key));

        $header = fn (string $name) => $response->header($name) !== '' ? (int) $response->header($name) : null;
        $ok = $response->successful();

        return [
            'snapshot_time' => $ok ? ($response->json('timestamp')) : null,
            'events' => $ok ? ($response->json('data') ?? []) : [],
            'credits_used' => $header('x-requests-last'),
            'credits_remaining' => $header('x-requests-remaining'),
            'status' => $response->status(),
            'message' => $ok ? null : (string) ($response->json('message') ?? $response->body()),
            'params' => $params,
        ];
    }

    /** Retry connection errors and 5xx only. Retrying a 401/422/429 cannot succeed and may waste paid calls. */
    private function shouldRetry(\Throwable $e): bool
    {
        return $e instanceof \Illuminate\Http\Client\ConnectionException
            || ($e instanceof \Illuminate\Http\Client\RequestException && $e->response->serverError());
    }

    /** When the key is supplied by a network proxy that injects the auth header, the placeholder must not be sent as a query parameter. */
    private function withKey(array $params, string $key): array
    {
        return $key === 'proxy-injected' ? $params : $params + ['apiKey' => $key];
    }
}

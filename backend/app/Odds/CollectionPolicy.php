<?php

namespace App\Odds;

use App\Models\ApiUsageLog;
use App\Models\OddsEvent;
use Carbon\CarbonInterface;

/**
 * Decides whether this scheduler tick should spend credits.
 * Dense near puck drop (to capture closing lines), sparse otherwise.
 */
class CollectionPolicy
{
    /** @return array{0: bool, 1: string} [shouldCollect, reason] */
    public function decide(CarbonInterface $now): array
    {
        $p = config('odds.policy');

        $cost = max(1, count(config('odds.markets')) * count(config('odds.regions')));
        $used = $this->creditsUsedThisMonth($now);
        if ($used + $cost > config('odds.monthly_credit_budget')) {
            return [false, "monthly budget reached ({$used}/".config('odds.monthly_credit_budget').')'];
        }

        $lastCall = ApiUsageLog::where('http_status', 200)->max('captured_at');
        $minutesSince = $lastCall ? $now->diffInMinutes($lastCall, true) : PHP_INT_MAX;

        $inClosing = OddsEvent::whereBetween('commence_time', [$now, $now->copy()->addMinutes($p['closing_window'])])->exists();
        if ($inClosing) {
            return $minutesSince >= $p['closing_interval']
                ? [true, 'closing window']
                : [false, 'closing window, waiting for interval'];
        }

        $upcoming = OddsEvent::whereBetween('commence_time', [$now, $now->copy()->addHours($p['horizon_hours'])])->exists();
        $interval = $upcoming ? $p['base_interval'] : $p['discovery_interval'];

        return $minutesSince >= $interval
            ? [true, $upcoming ? 'games within horizon' : 'discovery']
            : [false, "last call {$minutesSince} min ago, interval {$interval}"];
    }

    public function creditsUsedThisMonth(CarbonInterface $now): int
    {
        // Live collection only: historical backfills have their own explicit --max-credits cap.
        return (int) ApiUsageLog::where('endpoint', 'odds')
            ->where('captured_at', '>=', $now->copy()->utc()->startOfMonth())
            ->sum('credits_used');
    }
}

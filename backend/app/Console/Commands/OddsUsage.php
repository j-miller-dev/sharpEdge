<?php

namespace App\Console\Commands;

use App\Models\ApiUsageLog;
use App\Odds\CollectionPolicy;
use Illuminate\Console\Command;

class OddsUsage extends Command
{
    protected $signature = 'odds:usage';

    protected $description = 'Show credit use this month against the budget';

    public function handle(CollectionPolicy $policy): int
    {
        $used = $policy->creditsUsedThisMonth(now());
        $last = ApiUsageLog::latest('captured_at')->first();

        $this->line("Credits used this month (UTC): {$used} / ".config('odds.monthly_credit_budget'));
        $this->line('Provider-reported remaining: '.($last?->credits_remaining ?? 'unknown'));
        $this->line('Last call: '.($last?->captured_at ?? 'never'));

        return self::SUCCESS;
    }
}

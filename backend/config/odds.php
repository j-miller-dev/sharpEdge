<?php

return [
    'api_key' => env('ODDS_API_KEY'),
    'base_url' => env('ODDS_API_BASE_URL', 'https://api.the-odds-api.com/v4'),
    'sport' => env('ODDS_SPORT', 'icehockey_nhl'),

    // A credit is not a request: cost = markets x regions. Pinnacle is usually in "eu";
    // confirm with `php artisan odds:collect --force` and the bookmakers table before relying on it.
    'regions' => array_filter(explode(',', env('ODDS_REGIONS', 'us'))),
    'markets' => array_filter(explode(',', env('ODDS_MARKETS', 'h2h,totals'))),

    // Hard monthly ceiling (UTC calendar month). Free tier is 500.
    'monthly_credit_budget' => (int) env('ODDS_MONTHLY_CREDIT_BUDGET', 450),

    // When to call the API (minutes). The scheduler runs every 15 min; the policy decides.
    'policy' => [
        'discovery_interval' => (int) env('ODDS_DISCOVERY_INTERVAL', 360),   // nothing upcoming known
        'base_interval' => (int) env('ODDS_BASE_INTERVAL', 180),             // games within 24h
        'closing_window' => (int) env('ODDS_CLOSING_WINDOW', 45),            // minutes before puck drop
        'closing_interval' => (int) env('ODDS_CLOSING_INTERVAL', 15),
        'horizon_hours' => 24,
    ],
];

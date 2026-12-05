<?php

return [
    'base_url' => env('NHL_API_BASE_URL', 'https://api-web.nhle.com/v1'),
    // Politeness delay between requests. The API is unofficial and can change without notice.
    'delay_ms' => (int) env('NHL_API_DELAY_MS', 250),
    // 1 = preseason (skipped), 2 = regular season, 3 = playoffs.
    'game_types' => [2, 3],
];

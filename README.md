# SharpEdge

NHL analytics and modelling platform. Portfolio and modelling study only: no bet placement, no real bankroll.
See the blueprint (v3) for scope and phases.

## Layout

- `backend/`: Laravel API, scheduler, queues, odds collector (Phase 0).
- `python/`: modelling package (later phases).

## Phase 0: odds collector

Takes scheduled odds snapshots from The Odds API, stores them immutably, logs credit use, and flags closing lines.

```sh
cd backend
cp .env.example .env && php artisan key:generate
# set ODDS_API_KEY in .env, then:
php artisan migrate
php artisan odds:collect --force   # one snapshot now
php artisan odds:usage             # credits used vs budget
php artisan schedule:work          # or add `* * * * * php artisan schedule:run` to cron
php artisan test
```

How it spends credits (cost = markets x regions per call):

- A scheduler tick runs every 15 minutes; `CollectionPolicy` decides whether to call.
- Every 15 min inside the 45 min before puck drop (to capture closing lines), every 3 h when games are within 24 h, every 6 h otherwise.
- A hard monthly ceiling (`ODDS_MONTHLY_CREDIT_BUDGET`, default 450 of the 500 free) applies even to `--force`.
- `odds:mark-closing` flags the last pre-puck-drop snapshot of each price series (`is_closing`).

Open question: which region returns Pinnacle. Check the `bookmakers` table after a first run; Pinnacle is usually in `eu`.

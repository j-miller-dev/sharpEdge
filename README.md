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

## Deploying (Coolify on Hetzner)

Status: `docker-compose.yml` and `backend/Dockerfile` are written and the compose file validates, but the image has **not been build-tested yet**. Expect to fix small things on the first deploy.

1. Create a Hetzner Cloud server (CX22 or similar, Ubuntu 24.04, Falkenstein/Nuremberg or Ashburn), and install Coolify: `curl -fsSL https://cdn.coollabs.io/coolify/install.sh | sudo bash`.
2. In Coolify: new project, resource from this GitHub repo, build pack **Docker Compose**, base directory `/`, branch `main` (once merged).
3. Environment tab: set `APP_KEY` (`php artisan key:generate --show`), `DB_PASSWORD`, `ODDS_API_KEY`. Leave the `ODDS_*` defaults unless you change regions.
4. Deploy. Migrations run automatically. The `scheduler` service runs `schedule:work`, which drives `odds:collect` and `odds:mark-closing`.
5. Check: in the `scheduler` or `web` terminal, `php artisan odds:collect --force`, then `php artisan odds:usage`.
6. Back up the `pgdata` volume (Coolify scheduled backups): your odds history cannot be rebuilt.

## Phase 1: NHL data loaders

Source: the unofficial NHL web API (`api-web.nhle.com/v1`), polite 250 ms delay between calls.

```sh
php artisan nhl:load-schedule [from] [to]   # teams, games, scores (default: -3 to +10 days)
php artisan nhl:load-games --limit=50       # box score + play-by-play + shots for finished, unloaded games
php artisan nhl:backfill 2025               # whole 2025-26 season; resumable, re-run until it reports 0 pending
php artisan nhl:link-odds                   # attach odds_events to games by team name and start time
```

The scheduler runs the schedule load every 6 h, game loading every 30 min and odds linking hourly.
Every load is an idempotent upsert keyed on NHL ids; raw responses are kept in `raw_payloads` so derived rows can be rebuilt.

Tables: `teams`, `players`, `games`, `game_team_stats`, `player_game_stats`, `goalie_game_stats`, `shots` (one row per attempt with x/y, type, outcome, situation code; `xg` is filled by the Python xG model later), `raw_payloads`.

Verified against the live API on Postgres 16: goals in `shots` equal final scores, and goals + saves equal box-score shots on goal, for every loaded game.

Not built yet: MoneyPuck loader (Python), shift charts, the games dashboard.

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

Not built yet: shift charts, the games dashboard.

## Phase 1: MoneyPuck loader (Python)

Data: [MoneyPuck.com](https://moneypuck.com/data.htm), free for non-commercial use. **Credit MoneyPuck anywhere this data is shown.**
Only files listed on their data page are fetched, with a generic User-Agent, conditional requests (`If-Modified-Since`) and a local cache, so a re-run costs almost nothing when nothing changed.

```sh
cd python && python -m venv .venv && . .venv/bin/activate && pip install -e '.[dev]'
export DATABASE_URL=postgresql://user:pass@host/sharpedge   # migrated by Laravel first
sharpedge moneypuck                      # last three seasons
sharpedge moneypuck --seasons 2025 2026
sharpedge moneypuck --all                # every season (2007-08 onwards)
sharpedge moneypuck --every-hours 24     # keep running (used by the compose service)
DATABASE_URL=... pytest                  # DB tests roll back; skipped without DATABASE_URL
```

Tables (created by Laravel migrations, written by Python, reloaded per season so loads are idempotent):

- `mp_shots`: every unblocked shot attempt with MoneyPuck's `xg`, location, type, rebound/rush flags, skaters on ice and score before the shot. 2025: 119,271 rows. (MoneyPuck files contain no blocked shots.)
- `mp_team_games`: one row per team, game and situation (all, 5on5, 5on4, 4on5, other) with xG for/against (raw and score/venue/flurry adjusted), shot attempts, high-danger shots, penalties, faceoffs, hits, takeaways, giveaways.
- `mp_downloads`: last-modified and row count per source file.

Joining to the NHL tables: `nhl_game_id` equals `games.id` (MoneyPuck's short `game_id` is expanded to `season * 1_000_000 + game_id`). Shots join to our own `shots` on `(game, shooter, game-clock second)`: on a live check 471 of 472 unblocked shots matched, 469 with identical coordinates. It is a match key, not a unique key, since two shots by one player in the same second can collide. MoneyPuck's own `id` column is *not* the NHL event id and is not loaded.

Checks on real data: sum of `xg` / goals = 1.015 (2025) and 1.010 (2026); 1,394 games in 2025 including playoffs; 459 games so far in 2026.

- `mp_skater_seasons` / `mp_goalie_seasons`: regular-season player summaries by situation (individual xG, goals, assists, shots, on-ice xG/goals for and against; goalie xG against, goals against and danger splits). Goals saved above expected = `xg_against - goals_against`. Goalie goals against exclude empty-net goals (2025: 7,575 vs 8,086 team goals), skater goals match team goals to within 2.

Not loaded yet: line files, playoff player files, and seasons before 2025 unless you run `--all`.

## Phase 2: Poisson baseline and time-split backtest

```sh
cd python && sharpedge backtest --save     # tune on 2022-23, validate 2024-25, live 2026-27; writes model_versions + evaluations
sharpedge backtest --final                 # the 2025-26 holdout. Run ONCE, when the model under test is final.
```

Model (`sharpedge/models/poisson.py`): per-team attack and defence strengths plus home ice, fitted by weighted Poisson regression on regulation goals (ridge-shrunk, exponential recency weighting). Regulation score tied goes to extra time; the extra-time winner is a coin with the home side's historical share. Regulation goals are recovered from MoneyPuck goals and ice time (> 3600 s means extra time was played).

Backtest (`sharpedge/backtest.py`): walk-forward. Refit every 7 days on games from **strictly earlier dates**; regular season only; target is home win including OT/SO. Splits are by time: tune 2022-23, validate 2024-25, holdout 2025-26 (untouched), live 2026-27.

| Split | Games | Brier | Baseline Brier | Log loss | Baseline log loss | Brier skill |
|---|---|---|---|---|---|---|
| tune 2022-23 (best of 24 configs) | 2,624 | 0.2344 | 0.2491 | 0.6610 | 0.6913 | +5.9% (in-sample for the search) |
| validate 2024-25 | 1,312 | 0.2374 | 0.2465 | 0.6674 | 0.6860 | +3.7% |
| live 2026-27 (so far) | 459 | 0.2391 | 0.2506 | 0.6707 | 0.6944 | +4.6% |

Baseline = constant home-win rate from earlier games. Chosen: half-life 180 days, ridge 20 (an interior optimum: 120 and 365 days are both worse). Reliability bins are stored in `evaluations.calibration` and track the diagonal.

**Read this before believing the numbers.** The skill is surprisingly large for NHL, so it was attacked before being reported:

- A test shows changing any result inside the test window cannot change earlier predictions.
- Null test: with the real schedule and dates but coin-flip outcomes, the model scores *worse* than baseline (+0.001 to +0.003 Brier, three seeds), so the pipeline manufactures no skill.
- The result is unchanged using official NHL scores only (Brier 0.2375), and win/loss alone gives 0.2395, so it does not depend on MoneyPuck.
- Honest caveats: the half-life grid was first run at 5 values with the optimum on its edge; it was widened to 8 *after one look at validation* (validation was 0.2374 both times, and the optimum moved inside the grid on the tune split alone). The tune score is optimistic by construction. Splits are 1-2 seasons, so expect noise of roughly +/-0.003 Brier.
- **This is not evidence of an edge.** The benchmark that matters is the Pinnacle closing line, and no historical odds are loaded yet (`market_brier` / `mean_clv` columns are empty). The market very likely prices this information already.

Known limitations: regular season only; no goalies, rest or back-to-backs, injuries or xG yet (Phases 3-4); expansion/relocated teams start at league average; the 2008-13 MoneyPuck files are missing about 40 games a season, so those are dropped.

## Historical closing lines (paid Odds API plan)

Needed to benchmark the model against the market (Brier, closing-line value). Free tier has no historical access.

```sh
cd backend
# 1. Price the plan from your own games table. Calls nothing.
php artisan odds:backfill-closing 2023-09-01 2026-06-30 --dry-run --regions=eu --markets=h2h
# 2. One cheap call: which bookmakers come back? Is Pinnacle there?
php artisan odds:backfill-closing 2023-09-01 2026-06-30 --regions=eu --markets=h2h --probe
# 3. Spend, with a hard cap. Resumable: re-run the same command and it only fetches missing slots.
php artisan odds:backfill-closing 2023-09-01 2026-06-30 --regions=eu --markets=h2h --max-credits=8000
```

How it works: for each distinct NHL puck-drop time it takes one historical snapshot 5 minutes earlier, keeps only the games starting in that slot, and stores them with `is_closing = true`. A snapshot more than 30 min before puck drop (provider gap) is skipped, not stored. Historical calls cost 10 credits per region per market. Provider errors (e.g. plan lacks history) stop the run and record nothing; only connection errors and 5xx are retried. Historical spend is logged as `odds-historical` and does not count against the live `ODDS_MONTHLY_CREDIT_BUDGET`.

Real cost from this project's schedule (about 760 puck-drop slots per season, 1.7 games per slot):

| Scope | Credits |
|---|---|
| 1 season, eu, h2h | about 7,500 |
| 3 seasons (2023-24 to 2025-26), eu, h2h | 22,900 |
| 3 seasons, eu, h2h + totals | 45,800 |

Not yet run against the real API (no key here): the response shape follows the provider's documented `{timestamp, data}` format, tested with fakes only. Run `--probe` first.

## Player prop simulation engine (Rust + PyO3)

`sim/` is a Rust crate (PyO3 + rayon, built with maturin) exposing `sharpedge_sim`; `python/src/sharpedge/props.py` wraps it.

```sh
cd python && . .venv/bin/activate
pip install maturin && (cd ../sim && maturin develop --release)     # build once; needs a Rust toolchain
sharpedge props MacKinnon --season 2025 --stat shots --lines 3.5 4.5 5.5 --dispersion 8 --game-sd 0.12
python benchmarks/bench_sim.py
(cd ../sim && cargo test)            # Rust unit tests;  pytest runs the Python cross-checks
```

Model, per player per game (counts: shots on goal, goals, assists, points): minutes played ~ truncated Normal; a Gamma(k) player-game skill factor; mean-one lognormal factors shared by the whole game (pace) and by each team (power plays, score effects); then `Poisson(rate/60 x minutes x factors)`. With the shared factors off and fixed minutes it is exactly a Negative Binomial (Poisson if k = inf).

- **Seeded and reproducible:** output is split into fixed blocks with their own ChaCha streams, so the same seed gives the same array for any thread count (tested).
- **Correlated same-game props:** `simulate_game` simulates many players together; shots, points and opponents' shots then co-move through the shared factors. Correlations match the closed-form values to within 0.01 (tested). This is what same-game combinations need and independent per-player simulation can't give.
- **Validated:** exact Poisson and Negative Binomial tail probabilities (scipy) within 4.5 Monte Carlo standard errors at 2M sims; the Rust engine agrees with an independent numpy implementation; invalid inputs raise `ValueError`. Every summary reports its Monte Carlo error.

Measured speed (4 cores, 1 player with all features on): numpy 84 ms vs Rust 62 ms on one thread (**1.3x**) and 19 ms on four threads (**4.4x**) for 1M sims; 10M sims 872 ms vs 184 ms (4.7x). A whole game (36 players, 1M sims, correlated) takes 0.53 s versus 2.99 s for independent numpy loops (5.6x). So the honest summary is: numpy was already fast per thread; the win is multi-threading, determinism, and correlated multi-player games.

**Not calibrated yet.** `toi_sd`, `dispersion` and `game_sd` are placeholders, and the rate comes from a plain season average. The probabilities printed by `sharpedge props` are illustrative until these are fitted to per-game logs (needs the NHL game-detail backfill, `nhl:backfill`) and the rate is made opponent-, goalie- and lineup-aware (Phase 4b). Same for the Docker image: the Rust module is not in `python/Dockerfile` yet.

## Prop simulator calibration (variance parameters)

`sharpedge props-calibrate --stat all --bootstrap 200 --save` fits `toi_cv`, `dispersion`, `game_sd`, `team_sd`
by method of moments on 2024-09-01..2025-06-30 regular-season game logs (~39k player-games per stat) and scores
the result on later games (~64k player-games) against the old placeholders and plain Poisson. Fitted values are
stored in `prop_calibrations` and used by `sharpedge props` by default.

| stat | k (shape) | game_sd | team_sd | out-of-sample log score: calibrated / placeholder / Poisson |
|---|---|---|---|---|
| shots | 34 (25-52) | 0 | 0.105 | -1.5441 / -1.5462 / -1.5472 |
| goals | inf | 0 | 0 | identical (-0.4592) |
| assists | inf | 0 | 0.395 | -0.6537 / -0.6531 / -0.6531 |
| points | inf | 0 | 0.449 | -0.8523 / -0.8497 / -0.8498 |

Findings and caveats:
- Shots are mildly over-dispersed; the calibrated engine beats Poisson on log score (a small gain). Goals, assists and points are Poisson-like per player.
- Opponent covariance is negative for every stat (score effects), so `game_sd` is clamped to 0; the engine cannot represent negative cross-team correlation.
- Assists and points show strong teammate covariance (team_sd 0.4-0.45), which matters for same-game/joint outcomes, but the marginal engine is slightly *worse* than Poisson there: the fit asks for env variance the marginal excess CV does not support (c < 0). Treat marginals for these stats as Poisson; use team_sd only for joint questions.
- Calibration is only valid with the walk-forward EWMA rate estimator used to fit it. No market odds are involved, so none of this shows a betting edge.

## Phase 3: expected goals (xG)

`sharpedge xg [--save]` fits a gradient-boosted classifier (`python/src/sharpedge/xg.py`) on our own NHL play-by-play
unblocked attempts (shots on goal, misses, goals; shootouts excluded). Features: distance, angle, coordinates, shot type,
strength state, empty net, rebound proxy (time since the team's previous attempt), period and clock.
Trained on **2024-25 only**; 2025-26 and 2026-27 are scored out of sample. The 2025-26 season is the final holdout, so the
CLI does not print its metrics (xG values for it are still saved with `--save`, produced by the 2024-25 model).

| 2026-27, out of sample, 37,868 matched shots | log loss | Brier | AUC | Σxg / goals |
|---|---|---|---|---|
| ours | 0.2293 | 0.0627 | 0.773 | 1.013 |
| MoneyPuck | 0.2252 | 0.0617 | 0.786 | 1.002 |

Honest read: ours is calibrated (deciles within noise) but **worse than MoneyPuck** (correlation 0.88). MoneyPuck sees
non-shot events (rush, lateral/cross-ice passes, rebound angle) and we only have shot rows. Internal tuning on 2024-25
(train Oct-Feb, validate Mar-Jun): logistic AUC 0.765, boosted 0.789; hyperparameters barely mattered.
`shots.xg` holds cross-fitted values for 2024-25 (4 game-block folds) and 2024-25-model values afterwards.
Next steps: add last-event features from the full play-by-play, then test whether team xG ratings improve the game model.
This shows nothing about betting edge yet.

### Phase 3b: full play-by-play and last-event features

The raw play-by-play was already stored, so no new downloads. `sharpedge pbp-extract` flattens it into `play_events`
(1.07M events across 3,327 games; migration `..._000008`; idempotent). The xG model now also uses the immediately
preceding event of any type: its type, whether it was the same team's, time since, where it happened, distance and speed
moved, a rush flag (event within 4s in the neutral/defensive zone), rebound lateral shift, and score state.

| 2026-27 out of sample, 37,868 matched shots | log loss | Brier | AUC |
|---|---|---|---|
| ours, shots only | 0.2293 | 0.0627 | 0.773 |
| ours, + last event | 0.2271 | 0.0623 | 0.780 |
| MoneyPuck | 0.2252 | 0.0617 | 0.786 |

Internal 2024-25 validation moved log loss 0.2156 to 0.2135 and AUC 0.789 to 0.795. Correlation with MoneyPuck rose
0.88 to 0.89. The gap to MoneyPuck closed by about half but remains. Calibration holds (top decile slightly high:
0.273 predicted vs 0.256 actual). Remaining differences are likely MoneyPuck's shooter/goalie information and richer
sequences (e.g. passes), which we do not have. No betting-edge claim.

### Phase 3c: shooter and goalie quality

A second stage adds walk-forward player ratios on top of the stage-1 xG: `shooter_ratio = (goals + m)/(xG + m)` over the
shooter's earlier attempts, `goalie_ratio` likewise over earlier shots on goal (empty-net shots excluded), both using only
strictly earlier dates and shrunk toward 1 (m = 40 and 80 xG units). The stage is a two-coefficient logit offset on the
stage-1 xG fitted on 2024-25. (A boosted second stage using cumulative shot counts extrapolated badly and was dropped.)

| 2026-27 out of sample | log loss | AUC |
|---|---|---|
| stage 1 (shot + last event) | 0.22672 | 0.7806 |
| stage 2 (+ shooter, goalie) | 0.22645 | 0.7815 |
| MoneyPuck (matched shots) | 0.22523 | 0.7856 |

Fitted slopes on the log ratios: shooter 1.02 (so shooter finishing skill, shrunk, carries real signal), goalie -0.007
(no usable goalie signal at the shot level). The total gain is small (0.0003 log loss). Shrinkage was picked from a
coarse grid on 2024-25 validation where the differences were negligible; do not read a lot into it. The gap to MoneyPuck
remains. `shots.xg` now holds stage-2 values. 2025-26 metrics remain unreported (holdout).

## Phase 3d: team xG ratings in the moneyline model

`sharpedge backtest --xg` adds a second Poisson attack/defence model fitted on MoneyPuck's game-level expected goals
(`mp_team_games.xg_for`, raw or score-and-venue-adjusted) and blends it with the goals model in log space:
`lambda = lambda_goals^(1-w) * (scale * lambda_xg)^w`, where `scale` matches xG to the training regulation-goal level (xG includes extra time).
MoneyPuck's game xG covers every season, so the blend is tuned on 2022-23 and judged on 2024-25 and 2026-27 as before.
(Our own xG exists only from 2024-25, so it cannot be tuned this way; MoneyPuck's is used here and is credited to MoneyPuck.com.)

| split | goals only (log loss) | with xG | paired difference (95% CI, negative favours xG) |
|---|---|---|---|
| tune 2022-23 (chosen on this) | 0.6610 | 0.6604 | n/a |
| validate 2024-25, n=1,312 | 0.6674 | 0.6678 | +0.0004 (-0.0012, +0.0020) |
| live 2026-27, n=459 | 0.6707 | 0.6685 | -0.0022 (-0.0046, +0.0003) |

Chosen blend: weight 0.25, score/venue-adjusted xG, half-life 180 days. **Conclusion: no demonstrated improvement.**
The tune gain is within noise, validation is flat/slightly worse, and the live gain's interval includes zero. The
2025-26 holdout was not touched. The moneyline model still has no market comparison, so there is no evidence of a betting edge.

"""sharpedge CLI. Example: sharpedge moneypuck --seasons 2025 2026"""
from __future__ import annotations

import argparse
import os
import time
from datetime import date
from pathlib import Path

import psycopg

from .moneypuck import load, sources


def current_season(today: date | None = None) -> int:
    """Season start year: the NHL season rolls over in autumn."""
    t = today or date.today()
    return t.year if t.month >= 9 else t.year - 1


def run_moneypuck(args: argparse.Namespace) -> None:
    now = current_season()
    seasons = list(range(sources.FIRST_SHOT_SEASON, now + 1)) if args.all else (args.seasons or [now - 2, now - 1, now])
    cache = Path(args.cache_dir)
    only = set(args.only or ["shots", "team_games", "skaters", "goalies"])
    first_team = sources.FIRST_TEAM_SEASON
    with psycopg.connect(args.database_url) as conn:
        if "shots" in only:
            print(f"mp_shots loaded: {load.load_shots(conn, seasons, cache, args.force) or 'nothing changed'}")
        if "team_games" in only:
            r = load.load_team_games(conn, [s for s in seasons if s >= first_team], cache, args.force)
            print(f"mp_team_games loaded: {r or 'nothing changed'}")
        for kind in ("skaters", "goalies"):
            if kind in only:
                r = load.load_players(conn, kind, [s for s in seasons if s >= first_team], cache, args.force)
                print(f"mp_{kind[:-1]}_seasons loaded: {r or 'nothing changed'}")


def run_backtest(args: argparse.Namespace) -> None:
    from . import data, experiment
    from .backtest import walk_forward
    from .models.poisson import Params

    with psycopg.connect(args.database_url) as conn:
        games = data.load_games(conn)
        print(f"{games.height} regular-season games, {games['date'].min()} to {games['date'].max()}")

        if args.final:
            print("FINAL HOLDOUT: evaluate once with the parameters chosen on tune/validate")
            splits = ["holdout"]
        else:
            splits = ["validate", "live"]
        ranked = experiment.tune(games)
        print("\nTuning (2022-2023, sorted by log loss):")
        for p, r in ranked:
            print(f"  half_life={p.half_life_days!s:>6} ridge={p.ridge:>5}  brier={r.brier:.4f} log_loss={r.log_loss:.4f}  n={r.preds.height}")
        best, tuned = ranked[0]
        print(f"\nChosen: half_life={best.half_life_days} ridge={best.ridge}  (baseline brier={tuned.baseline_brier:.4f} log_loss={tuned.baseline_log_loss:.4f})")

        blend = None
        if args.xg:
            ranked_x = experiment.tune_xg(games, best)
            print("\nxG blend tuning (2022-2023, best five by log loss; goals-only is the row above):")
            for b, r in ranked_x[:5]:
                print(f"  weight={b.weight} kind={b.kind} half_life={b.half_life_days}  brier={r.brier:.4f} log_loss={r.log_loss:.4f}")
            blend = ranked_x[0][0]
            print(f"Chosen blend: {blend}")
            if ranked_x[0][1].log_loss >= tuned.log_loss:
                print("  (no tune-season improvement over goals only; blend reported anyway for transparency)")

        for split in splits:
            start, end = experiment.window(split)
            if blend:
                r0, r1 = walk_forward(games, start, end, best), walk_forward(games, start, end, best, xg=blend)
                d = experiment.paired_difference(r1, r0)
                print(f"{split:>9} n={r0.preds.height}: goals-only log_loss={r0.log_loss:.4f} brier={r0.brier:.4f} | "
                      f"with xG log_loss={r1.log_loss:.4f} brier={r1.brier:.4f} | paired log-loss diff {d['mean']:+.5f} "
                      f"(95% CI {d['lo']:+.5f}, {d['hi']:+.5f}; negative favours xG)")
                continue
            r = walk_forward(games, start, end, best)
            if not r.preds.height:
                print(f"{split}: no games"); continue
            print(f"{split:>9} {start}..{end} n={r.preds.height}: brier={r.brier:.4f} log_loss={r.log_loss:.4f} | "
                  f"baseline brier={r.baseline_brier:.4f} log_loss={r.baseline_log_loss:.4f} | "
                  f"skill vs baseline (brier) {100 * (1 - r.brier / r.baseline_brier):+.2f}%")
            if args.save:
                with conn.transaction():
                    experiment.save(conn, "poisson-baseline", best, split, r, games["date"].max())


def latest_calibration(conn, stat: str):
    row = conn.execute("SELECT params, trained_through FROM prop_calibrations WHERE stat = %s ORDER BY id DESC LIMIT 1", (stat,)).fetchone()
    return (row[0], row[1]) if row else (None, None)


def run_props(args: argparse.Namespace) -> None:
    import math

    from . import props

    with psycopg.connect(args.database_url) as conn:
        r = props.season_rate(conn, args.player, args.season, args.stat)
        cal, through = latest_calibration(conn, args.stat)

    explicit = [args.toi_sd, args.dispersion, args.game_sd]
    if cal and all(v is None for v in explicit):
        toi_sd = cal["toi_cv"] * r["toi_mean"]
        disp = cal["dispersion"] if cal["dispersion"] is not None else math.inf
        game_sd = math.sqrt(cal["game_sd"] ** 2 + cal["team_sd"] ** 2)  # one player sees both shared factors as one
        source = f"calibrated on logs through {through}"
    else:
        toi_sd = args.toi_sd if args.toi_sd is not None else 2.0
        disp = args.dispersion if args.dispersion is not None else math.inf
        game_sd = args.game_sd if args.game_sd is not None else 0.0
        source = "MANUAL parameters" if any(v is not None for v in explicit) else "UNCALIBRATED placeholders (run `sharpedge props-calibrate --save`)"
    spec = props.PropSpec(rate_per60=r["rate_per60"], toi_mean=r["toi_mean"], toi_sd=toi_sd, dispersion=disp)
    x = props.simulate(spec, args.n, args.seed, game_sd=game_sd)
    lines = args.lines or [round(r["rate_per60"] * r["toi_mean"] / 60 - 0.5) + 0.5 + d for d in (-1, 0, 1)]
    s = props.summary(x, [max(0.5, l) for l in lines])
    print(f"{r['name']} {args.season}: {r['events']:.0f} {args.stat} in {r['games']} games -> {r['rate_per60']:.2f} per 60, {r['toi_mean']:.1f} min/game")
    print(f"Simulated {args.n:,} games (seed {args.seed}; toi_sd={toi_sd:.2f} min, dispersion={disp:.1f}, game_sd={game_sd:.3f}; {source}): "
          f"mean {s['mean']:.3f}, sd {s['sd']:.3f}, median {s['quantiles'][0.5]:.0f}")
    for line, v in s["lines"].items():
        print(f"  {args.stat} over {line}: {100 * v['over']:5.1f}%  under: {100 * v['under']:5.1f}%  (+/- {100 * 1.96 * v['se']:.2f}% MC error)")
    print("NOTE: uses the player's plain season average rate; opponent, goalie and lineup adjustments are not in yet.")


def run_props_calibrate(args: argparse.Namespace) -> None:
    import datetime as dt
    import json

    import numpy as np

    from . import props_calibrate as pc

    start, through = dt.date.fromisoformat(args.train_from), dt.date.fromisoformat(args.train_through)
    stats = list(pc.STAT_SQL) if args.stat == "all" else [args.stat]
    with psycopg.connect(args.database_url) as conn:
        logs = pc.load_logs(conn)
        print(f"{logs.height:,} player-games, {logs['game_id'].n_unique():,} games, {logs['date'].min()} to {logs['date'].max()}")
        for stat in stats:
            df = pc.expected_counts(logs, stat, args.half_life_games, args.prior_minutes).drop_nulls("lam")
            df = df.filter(df["lam"] > 0.02)
            train = df.filter((df["date"] >= start) & (df["date"] <= through))
            test = df.filter(df["date"] > through)
            col = pc.STAT_SQL[stat]
            est, ci = pc.moment_estimates(train["game_id"], train["team_id"], train["is_home"], train["lam"], train[col], train["toi"],
                                          train["toi_hat"], bootstrap=args.bootstrap)
            print(f"\n=== {stat}: fitted on {train.height:,} player-games ({start}..{through}), tested on {test.height:,} later ones ===")
            print(f"  excess CV^2 (c) {est.c:.4f} {ci['c']} | teammate cov {est.s_team:.4f} {ci['s_team']} | opponent cov {est.s_opp:.4f} {ci['s_opp']}")
            print(f"  -> toi_cv {est.toi_cv:.3f} | dispersion k {est.dispersion:.2f} {ci['dispersion']} | game_sd {est.game_sd:.3f} {ci['game_sd']} | team_sd {est.team_sd:.3f} {ci['team_sd']}")
            for n_ in est.notes:
                print(f"  note: {n_}")
            if test.height == 0:
                print("  no test data after the training window")
                continue
            ev = pc.evaluate(test[col], test["lam"], test["toi_hat"], est.as_params(), stat)
            print(f"  out of sample: actual/predicted mean {ev['mean_ratio']:.3f} | mean log score per player-game: " +
                  ", ".join(f"{m} {v['mean_logscore']:.4f}" for m, v in ev["models"].items()))
            print("  over/under lines (Brier; lower is better):")
            for line, row in ev["lines"].items():
                print(f"    over {line}: base rate {row['observed_rate']:.3f} | " +
                      " | ".join(f"{m} {row[m]['brier']:.5f} (mean p {row[m]['mean_p']:.3f})" for m in ("calibrated", "placeholder", "poisson")))
            if args.save:
                params = {**est.as_params(), "dispersion": None if not np.isfinite(est.dispersion) else est.dispersion,
                          "intervals": {k: list(v) for k, v in ci.items()}}
                conn.execute(
                    "INSERT INTO prop_calibrations (stat, params, estimator, trained_from, trained_through, n_rows, evaluation) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    (stat, json.dumps(params), json.dumps({"half_life_games": args.half_life_games, "prior_minutes": args.prior_minutes, "min_games": 10}),
                     start, through, train.height, json.dumps(ev)))
                conn.commit()
                print("  saved.")


def run_xg(args: argparse.Namespace) -> None:
    import json
    import numpy as np
    from . import xg
    with psycopg.connect(args.database_url) as conn:
        df = xg.featurize(xg.load_shots(conn))
        train_mask = (df["date"] < date.fromisoformat(xg.TRAIN_END)).to_numpy()
        train, test = df.filter(train_mask), df.filter(~train_mask)
        print(f"{df.height:,} unblocked attempts; train {train.height:,} (before {xg.TRAIN_END}), out-of-sample {test.height:,}")
        model = xg.fit_boosted(xg.matrix(train), train["goal"].to_numpy())
        p_test = model.predict_proba(xg.matrix(test))[:, 1]
        for season in sorted(set(test["season"].to_list())):
            m = (test["season"] == season).to_numpy()
            if season >= 20252026 and not args.include_holdout_season and season == 20252026:
                print(f"  season {season}: skipped in the report (final holdout season); xG still saved with --save")
                continue
            print(f"  season {season}:", json.dumps(xg.score(test["goal"].to_numpy()[m], p_test[m])))
        print("calibration (out of sample, deciles):")
        for r in xg.calibration_table(test["goal"].to_numpy(), p_test):
            print(f"  bin {r['bin']}: n={r['n']:>6} predicted {r['mean_p']:.4f} actual {r['rate']:.4f}")
        # --- stage 2: shooter finishing and goalie quality (walk-forward ratios, logit offset on the stage-1 xG) ---
        p_train = xg.cross_fitted(train)
        base_all = np.empty(df.height)
        base_all[train_mask], base_all[~train_mask] = p_train, p_test
        full = xg.identity_features(df, base_all, args.m_shooter, args.m_goalie)
        coef = xg.fit_offset(full.filter(train_mask), p_train)
        p2_test = xg.apply_offset(full.filter(~train_mask), p_test, coef)
        print(f"stage 2 coefficients: shooter {coef[0]:.3f}, goalie {coef[1]:.3f} (on log ratio)")
        live_m = (test["season"] == 20262027).to_numpy()
        yl = test["goal"].to_numpy()[live_m]
        print("  2026-27 stage 1:", json.dumps(xg.score(yl, p_test[live_m])))
        print("  2026-27 stage 2:", json.dumps(xg.score(yl, p2_test[live_m])))
        live = test.filter(test["season"] == 20262027)
        cmp = xg.compare_moneypuck(conn, live, p2_test[live_m], [2026])
        print("vs MoneyPuck on matched 2026-27 shots:", json.dumps(cmp, indent=1))
        if args.save:
            p_all = np.concatenate([xg.apply_offset(full.filter(train_mask), p_train, coef), p2_test])
            order = np.concatenate([np.where(train_mask)[0], np.where(~train_mask)[0]])
            rows = [(float(p), int(g), int(e)) for p, g, e in zip(p_all, df["game_id"].to_numpy()[order], df["event_id"].to_numpy()[order])]
            with conn.cursor() as cur:
                cur.executemany("UPDATE shots SET xg = %s WHERE game_id = %s AND event_id = %s", rows)
            conn.commit()
            print(f"saved xG for {len(rows):,} shots (2024-25 cross-fitted; later seasons from the 2024-25 model)")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="sharpedge")
    sub = p.add_subparsers(dest="cmd", required=True)
    mp = sub.add_parser("moneypuck", help="Load MoneyPuck shots (with xG), team game-by-game and player season data")
    mp.add_argument("--seasons", type=int, nargs="*", help="Season start years, e.g. 2025 2026 (default: last three)")
    mp.add_argument("--all", action="store_true", help="Every season MoneyPuck publishes")
    mp.add_argument("--only", nargs="*", choices=["shots", "team_games", "skaters", "goalies"], help="Subset of tables to load")
    mp.add_argument("--force", action="store_true", help="Ignore cache and conditional headers")
    mp.add_argument("--every-hours", type=float, help="Keep running, repeating every N hours")
    mp.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    mp.add_argument("--cache-dir", default=os.environ.get("SHARPEDGE_CACHE", ".cache/moneypuck"))
    bt = sub.add_parser("backtest", help="Walk-forward backtest of the Poisson baseline (validate + live; --final for the holdout)")
    bt.add_argument("--xg", action="store_true", help="also tune and report the expected-goals blend")
    bt.add_argument("--final", action="store_true", help="Evaluate the untouched holdout season. Do this once.")
    bt.add_argument("--save", action="store_true", help="Write model_versions / evaluations rows")
    bt.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    pr = sub.add_parser("props", help="Simulate a player prop (shots, goals, assists, points) from a season rate")
    pr.add_argument("player", help="NHL player id or a name fragment")
    pr.add_argument("--season", type=int, default=current_season())
    pr.add_argument("--stat", choices=["shots", "goals", "assists", "points"], default="shots")
    pr.add_argument("--lines", type=float, nargs="*")
    pr.add_argument("--n", type=int, default=1_000_000)
    pr.add_argument("--seed", type=int, default=1)
    pr.add_argument("--toi-sd", type=float, help="minutes; default: latest calibration")
    pr.add_argument("--dispersion", type=float, help="Gamma shape k (inf = Poisson); default: latest calibration")
    pr.add_argument("--game-sd", type=float, help="log-sd of the shared pace factor; default: latest calibration")
    pr.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    pc_ = sub.add_parser("props-calibrate", help="Fit the prop simulator's variance parameters to per-game logs; evaluate out of sample")
    pc_.add_argument("--stat", choices=["shots", "goals", "assists", "points", "all"], default="shots")
    pc_.add_argument("--train-from", default="2024-09-01")
    pc_.add_argument("--train-through", default="2025-06-30", help="later games are the out-of-sample test")
    pc_.add_argument("--half-life-games", type=float, default=25.0)
    pc_.add_argument("--prior-minutes", type=float, default=300.0)
    pc_.add_argument("--bootstrap", type=int, default=200)
    pc_.add_argument("--save", action="store_true")
    pc_.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    pe = sub.add_parser("pbp-extract", help="Flatten stored play-by-play payloads into the play_events table")
    pe.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    xg_ = sub.add_parser("xg", help="Fit the xG model on 2024-25 shots; score later seasons and compare with MoneyPuck")
    xg_.add_argument("--save", action="store_true", help="write xg into the shots table")
    xg_.add_argument("--m-shooter", type=float, default=40.0, help="shrinkage (in xG units) for shooter finishing ratio")
    xg_.add_argument("--m-goalie", type=float, default=80.0)
    xg_.add_argument("--include-holdout-season", action="store_true")
    xg_.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    args = p.parse_args(argv)
    if not args.database_url:
        p.error("set DATABASE_URL or pass --database-url")

    if args.cmd == "pbp-extract":
        from . import pbp
        with psycopg.connect(args.database_url) as conn:
            print(f"inserted {pbp.extract(conn):,} events")
        return
    if args.cmd == "xg":
        return run_xg(args)
    if args.cmd == "props":
        return run_props(args)
    if args.cmd == "props-calibrate":
        return run_props_calibrate(args)
    if args.cmd == "backtest":
        return run_backtest(args)

    while True:
        run_moneypuck(args)
        if not args.every_hours:
            break
        time.sleep(args.every_hours * 3600)


if __name__ == "__main__":
    main()

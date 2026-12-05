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

        for split in splits:
            start, end = experiment.window(split)
            r = walk_forward(games, start, end, best)
            if not r.preds.height:
                print(f"{split}: no games"); continue
            print(f"{split:>9} {start}..{end} n={r.preds.height}: brier={r.brier:.4f} log_loss={r.log_loss:.4f} | "
                  f"baseline brier={r.baseline_brier:.4f} log_loss={r.baseline_log_loss:.4f} | "
                  f"skill vs baseline (brier) {100 * (1 - r.brier / r.baseline_brier):+.2f}%")
            if args.save:
                with conn.transaction():
                    experiment.save(conn, "poisson-baseline", best, split, r, games["date"].max())


def run_props(args: argparse.Namespace) -> None:
    import numpy as np

    from . import props

    with psycopg.connect(args.database_url) as conn:
        r = props.season_rate(conn, args.player, args.season, args.stat)
    spec = props.PropSpec(rate_per60=r["rate_per60"], toi_mean=r["toi_mean"], toi_sd=args.toi_sd, dispersion=args.dispersion)
    x = props.simulate(spec, args.n, args.seed, game_sd=args.game_sd)
    lines = args.lines or [round(r["rate_per60"] * r["toi_mean"] / 60 - 0.5) + 0.5 + d for d in (-1, 0, 1)]
    s = props.summary(x, [max(0.5, l) for l in lines])
    print(f"{r['name']} {args.season}: {r['events']:.0f} {args.stat} in {r['games']} games -> {r['rate_per60']:.2f} per 60, {r['toi_mean']:.1f} min/game")
    print(f"Simulated {args.n:,} games (seed {args.seed}, toi_sd={args.toi_sd}, dispersion={args.dispersion}, game_sd={args.game_sd}): "
          f"mean {s['mean']:.3f}, sd {s['sd']:.3f}, median {s['quantiles'][0.5]:.0f}")
    for line, v in s["lines"].items():
        print(f"  {args.stat} over {line}: {100 * v['over']:5.1f}%  under: {100 * v['under']:5.1f}%  (+/- {100 * 1.96 * v['se']:.2f}% MC error)")
    print("NOTE: toi_sd, dispersion and game_sd are NOT calibrated yet; the probabilities are illustrative until fitted to game logs.")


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
    pr.add_argument("--toi-sd", type=float, default=2.0)
    pr.add_argument("--dispersion", type=float, default=float("inf"))
    pr.add_argument("--game-sd", type=float, default=0.0)
    pr.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    args = p.parse_args(argv)
    if not args.database_url:
        p.error("set DATABASE_URL or pass --database-url")

    if args.cmd == "props":
        return run_props(args)
    if args.cmd == "backtest":
        return run_backtest(args)

    while True:
        run_moneypuck(args)
        if not args.every_hours:
            break
        time.sleep(args.every_hours * 3600)


if __name__ == "__main__":
    main()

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
    with psycopg.connect(args.database_url) as conn:
        shots = load.load_shots(conn, seasons, cache, args.force)
        teams = load.load_team_games(conn, [s for s in seasons if s >= sources.FIRST_TEAM_SEASON], cache, args.force)
        skaters = load.load_players(conn, "skaters", seasons, cache, args.force)
        goalies = load.load_players(conn, "goalies", seasons, cache, args.force)
    print(f"mp_skater_seasons loaded: {skaters or 'nothing changed'}")
    print(f"mp_goalie_seasons loaded: {goalies or 'nothing changed'}")
    print(f"mp_shots loaded: {shots or 'nothing changed'}")
    print(f"mp_team_games loaded: {teams or 'nothing changed'}")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="sharpedge")
    sub = p.add_subparsers(dest="cmd", required=True)
    mp = sub.add_parser("moneypuck", help="Load MoneyPuck shots (with xG), team game-by-game and player season data")
    mp.add_argument("--seasons", type=int, nargs="*", help="Season start years, e.g. 2025 2026 (default: last three)")
    mp.add_argument("--all", action="store_true", help="Every season MoneyPuck publishes")
    mp.add_argument("--force", action="store_true", help="Ignore cache and conditional headers")
    mp.add_argument("--every-hours", type=float, help="Keep running, repeating every N hours")
    mp.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    mp.add_argument("--cache-dir", default=os.environ.get("SHARPEDGE_CACHE", ".cache/moneypuck"))
    args = p.parse_args(argv)
    if not args.database_url:
        p.error("set DATABASE_URL or pass --database-url")

    while True:
        run_moneypuck(args)
        if not args.every_hours:
            break
        time.sleep(args.every_hours * 3600)


if __name__ == "__main__":
    main()

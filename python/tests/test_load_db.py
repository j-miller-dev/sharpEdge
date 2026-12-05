"""Needs a Postgres migrated by Laravel (php artisan migrate). Set DATABASE_URL; everything rolls back."""
import os
from pathlib import Path

import polars as pl
import psycopg
import pytest

from sharpedge.moneypuck import load, transform
from sharpedge.moneypuck.download import Fetched

FIX = Path(__file__).parent / "fixtures"
pytestmark = pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="DATABASE_URL not set")


@pytest.fixture
def conn():
    c = psycopg.connect(os.environ["DATABASE_URL"])
    c.execute("BEGIN")
    # Use a season no real load would touch so the rollback is the only cleanup needed.
    yield c
    c.rollback()
    c.close()


def shots(season=1999):
    df = transform.shots_frame(transform.read_csv(FIX / "shots_sample.csv"))
    return df.with_columns(pl.lit(season).alias("season"), (pl.lit(season) * 1_000_000 + pl.col("nhl_game_id") % 1_000_000).alias("nhl_game_id"))


def test_replace_seasons_is_idempotent_and_replaces(conn):
    df = shots()
    assert load.replace_seasons(conn, "mp_shots", df) == df.height
    load.replace_seasons(conn, "mp_shots", df.head(3))
    assert conn.execute("SELECT count(*) FROM mp_shots WHERE season = 1999").fetchone()[0] == 3
    load.replace_seasons(conn, "mp_shots", df)
    assert conn.execute("SELECT count(*) FROM mp_shots WHERE season = 1999").fetchone()[0] == df.height


def test_loaded_values_round_trip(conn):
    df = shots()
    load.replace_seasons(conn, "mp_shots", df)
    goal = conn.execute("SELECT goal, on_goal, xg, shot_type FROM mp_shots WHERE season=1999 AND event='GOAL' LIMIT 1").fetchone()
    assert goal[0] is True and goal[1] is True and 0 < goal[2] < 1


def test_team_games_load_and_download_record(conn):
    df = transform.team_games_frame(transform.read_csv(FIX / "teams_sample.csv")).with_columns(pl.lit(1999).alias("season"), (pl.lit(1999020003)).alias("nhl_game_id"))
    assert load.replace_seasons(conn, "mp_team_games", df) == df.height
    load._record(conn, "test://x", Fetched(FIX, True, "stamp", None, 10), df.height)
    assert load._previous(conn, "test://x") == ("stamp", None)


def test_player_tables_load_and_replace(conn):
    for kind, table, frame in (("skaters", "mp_skater_seasons", transform.skaters_frame),
                               ("goalies", "mp_goalie_seasons", transform.goalies_frame)):
        df = frame(transform.read_csv(FIX / f"{kind}_sample.csv")).with_columns(pl.lit(1999).alias("season"))
        assert load.replace_seasons(conn, table, df) == df.height
        load.replace_seasons(conn, table, df)  # idempotent
        assert conn.execute(f"SELECT count(*) FROM {table} WHERE season = 1999").fetchone()[0] == df.height

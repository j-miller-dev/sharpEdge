from pathlib import Path

import polars as pl

from sharpedge.moneypuck import transform

FIX = Path(__file__).parent / "fixtures"


def test_shots_frame_maps_ids_and_types():
    raw = transform.read_csv(FIX / "shots_sample.csv")
    df = transform.shots_frame(raw)

    assert df.columns == transform.SHOT_ORDER
    assert df.height == raw.height
    # Short game_id 20001 in season 2026 is NHL game 2026020001.
    assert set(df["nhl_game_id"]) >= {2026020001}
    assert (df["nhl_game_id"] == raw["season"] * 1_000_000 + raw["game_id"]).all()
    assert df["goal"].dtype == pl.Boolean and df["is_home_team"].dtype == pl.Boolean
    assert df["xg"].is_between(0, 1).all()
    # A goal row is flagged as goal and on goal.
    goals = df.filter(pl.col("event") == "GOAL")
    assert goals["goal"].all() and goals["on_goal"].all()
    # (nhl_game_id, shot_id) is the primary key.
    assert df.select(pl.struct("nhl_game_id", "shot_id").n_unique()).item() == df.height


def test_shots_frame_keeps_missing_shot_type_as_null():
    df = transform.shots_frame(transform.read_csv(FIX / "shots_sample.csv"))
    assert df["shot_type"].null_count() >= 1


def test_team_games_frame_one_row_per_team_game_situation():
    df = transform.team_games_frame(transform.read_csv(FIX / "teams_sample.csv"))

    assert df.columns == transform.TEAM_ORDER
    assert set(df["situation"]) == {"all", "5on5", "5on4", "4on5", "other"}
    assert df.select(pl.struct("nhl_game_id", "team", "situation").n_unique()).item() == df.height
    assert df["is_home"].dtype == pl.Boolean
    assert df["game_date"].dtype == pl.Date
    assert df["goals_for"].dtype == pl.Int64
    # Both teams' rows are mirror images: one team's "for" is the other's "against".
    a = df.filter(pl.col("situation") == "all")
    assert a.height == 2
    x, y = a.row(0, named=True), a.row(1, named=True)
    assert x["goals_for"] == y["goals_against"] and x["xg_for"] == y["xg_against"]
    assert x["is_home"] != y["is_home"]


def test_skaters_frame_columns_and_types():
    raw = transform.read_csv(FIX / "skaters_sample.csv")
    df = transform.skaters_frame(raw)
    assert df.columns == list(transform.SKATER_COLUMNS.values())
    assert df.height == raw.height
    assert df["player_id"].dtype == pl.Int64 and df["goals"].dtype == pl.Float64
    assert df.select(pl.struct("player_id", "season", "team", "situation").n_unique()).item() == df.height
    assert df.drop_nulls(subset=[c for c in df.columns if c not in ("game_score", "ixg")]).height == df.height


def test_goalies_frame_gives_gsax_inputs():
    df = transform.goalies_frame(transform.read_csv(FIX / "goalies_sample.csv"))
    assert df.columns == list(transform.GOALIE_COLUMNS.values())
    a = df.filter(pl.col("situation") == "all")
    assert (a["xg_against"] > 0).all() and (a["shots_on_goal_against"] >= a["goals_against"]).all()

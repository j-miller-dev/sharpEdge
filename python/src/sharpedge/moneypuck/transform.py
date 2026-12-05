"""Pure transforms from MoneyPuck CSV columns to our table columns. No I/O, no database."""
from __future__ import annotations

import polars as pl

NULLS = ["NA", ""]

# MoneyPuck column -> our column
SHOT_COLUMNS = {
    "shotID": "shot_id", "season": "season", "isPlayoffGame": "is_playoff", "period": "period",
    "time": "game_seconds", "event": "event", "goal": "goal", "shotWasOnGoal": "on_goal", "xGoal": "xg",
    "teamCode": "shooting_team", "isHomeTeam": "is_home_team", "homeTeamCode": "home_team", "awayTeamCode": "away_team",
    "shooterPlayerId": "shooter_id", "goalieIdForShot": "goalie_id", "shotType": "shot_type",
    "xCord": "x", "yCord": "y", "shotDistance": "distance", "shotAngle": "angle",
    "shotRebound": "rebound", "shotRush": "rush", "shotOnEmptyNet": "empty_net",
    "homeSkatersOnIce": "home_skaters", "awaySkatersOnIce": "away_skaters",
    "homeTeamGoals": "home_goals", "awayTeamGoals": "away_goals",
    "timeSinceLastEvent": "seconds_since_last_event", "lastEventCategory": "last_event",
}
SHOT_BOOLS = ["is_playoff", "goal", "on_goal", "is_home_team", "rebound", "rush", "empty_net"]
SHOT_ORDER = ["nhl_game_id", *[c for c in SHOT_COLUMNS.values()]]

TEAM_COLUMNS = {
    "gameId": "nhl_game_id", "playerTeam": "team", "situation": "situation", "season": "season",
    "gameDate": "game_date", "home_or_away": "is_home", "opposingTeam": "opponent", "playoffGame": "is_playoff",
    "iceTime": "ice_time", "xGoalsFor": "xg_for", "xGoalsAgainst": "xg_against",
    "scoreVenueAdjustedxGoalsFor": "score_venue_adj_xg_for", "scoreVenueAdjustedxGoalsAgainst": "score_venue_adj_xg_against",
    "flurryScoreVenueAdjustedxGoalsFor": "flurry_score_venue_adj_xg_for",
    "flurryScoreVenueAdjustedxGoalsAgainst": "flurry_score_venue_adj_xg_against",
    "goalsFor": "goals_for", "goalsAgainst": "goals_against",
    "shotAttemptsFor": "shot_attempts_for", "shotAttemptsAgainst": "shot_attempts_against",
    "shotsOnGoalFor": "shots_on_goal_for", "shotsOnGoalAgainst": "shots_on_goal_against",
    "highDangerxGoalsFor": "high_danger_xg_for", "highDangerxGoalsAgainst": "high_danger_xg_against",
    "highDangerShotsFor": "high_danger_shots_for", "highDangerShotsAgainst": "high_danger_shots_against",
    "penaltiesFor": "penalties_for", "penaltiesAgainst": "penalties_against",
    "faceOffsWonFor": "faceoffs_won_for", "faceOffsWonAgainst": "faceoffs_won_against",
    "hitsFor": "hits_for", "hitsAgainst": "hits_against",
    "takeawaysFor": "takeaways_for", "takeawaysAgainst": "takeaways_against",
    "giveawaysFor": "giveaways_for", "giveawaysAgainst": "giveaways_against",
}
TEAM_ORDER = list(TEAM_COLUMNS.values())
TEAM_INTS = [c for c in TEAM_ORDER if c.endswith(("_for", "_against")) and not c.startswith(
    ("xg", "score", "flurry", "high_danger_xg"))]


def read_csv(path) -> pl.DataFrame:
    return pl.read_csv(path, infer_schema_length=10000, null_values=NULLS)


def shots_frame(raw: pl.DataFrame) -> pl.DataFrame:
    """MoneyPuck shots -> mp_shots rows. nhl_game_id = season * 1_000_000 + short game_id."""
    df = raw.select(["game_id", *SHOT_COLUMNS]).rename(SHOT_COLUMNS)
    df = df.with_columns((pl.col("season") * 1_000_000 + pl.col("game_id")).alias("nhl_game_id")).drop("game_id")
    df = df.with_columns([pl.col(c).cast(pl.Float64).fill_null(0).cast(pl.Int8).cast(pl.Boolean) for c in SHOT_BOOLS])
    df = df.with_columns([pl.col(c).cast(pl.Float64).round(0).cast(pl.Int64, strict=False)
                          for c in ("x", "y", "shooter_id", "goalie_id")])
    df = df.with_columns([pl.col(c).cast(pl.Float64).fill_null(0).cast(pl.Int64)
                          for c in ("home_skaters", "away_skaters", "home_goals", "away_goals")])
    return df.select(SHOT_ORDER)


def team_games_frame(raw: pl.DataFrame) -> pl.DataFrame:
    """MoneyPuck team game-by-game -> mp_team_games rows (one per team, game, situation)."""
    df = raw.select(list(TEAM_COLUMNS)).rename(TEAM_COLUMNS)
    df = df.with_columns([
        (pl.col("is_home") == "HOME").alias("is_home"),
        pl.col("is_playoff").cast(pl.Int8).cast(pl.Boolean),
        pl.col("game_date").cast(pl.Utf8).str.strptime(pl.Date, "%Y%m%d"),
        *[pl.col(c).cast(pl.Float64).fill_null(0).round(0).cast(pl.Int64) for c in TEAM_INTS],
    ])
    return df.select(TEAM_ORDER)


SKATER_COLUMNS = {
    "playerId": "player_id", "season": "season", "team": "team", "situation": "situation", "name": "name",
    "position": "position", "games_played": "games_played", "icetime": "ice_time", "shifts": "shifts",
    "gameScore": "game_score", "I_F_xGoals": "ixg", "I_F_goals": "goals", "I_F_primaryAssists": "primary_assists",
    "I_F_secondaryAssists": "secondary_assists", "I_F_points": "points", "I_F_shotsOnGoal": "shots_on_goal",
    "I_F_shotAttempts": "shot_attempts", "I_F_hits": "hits", "I_F_takeaways": "takeaways",
    "I_F_giveaways": "giveaways", "penalties": "penalties", "I_F_highDangerShots": "high_danger_shots",
    "I_F_highDangerxGoals": "high_danger_xg", "OnIce_F_xGoals": "on_ice_xg_for", "OnIce_A_xGoals": "on_ice_xg_against",
    "OnIce_F_goals": "on_ice_goals_for", "OnIce_A_goals": "on_ice_goals_against",
    "OnIce_F_shotAttempts": "on_ice_shot_attempts_for", "OnIce_A_shotAttempts": "on_ice_shot_attempts_against",
}
GOALIE_COLUMNS = {
    "playerId": "player_id", "season": "season", "team": "team", "situation": "situation", "name": "name",
    "games_played": "games_played", "icetime": "ice_time", "xGoals": "xg_against", "goals": "goals_against",
    "ongoal": "shots_on_goal_against", "lowDangerShots": "low_danger_shots", "mediumDangerShots": "medium_danger_shots",
    "highDangerShots": "high_danger_shots", "lowDangerxGoals": "low_danger_xg", "mediumDangerxGoals": "medium_danger_xg",
    "highDangerxGoals": "high_danger_xg", "lowDangerGoals": "low_danger_goals",
    "mediumDangerGoals": "medium_danger_goals", "highDangerGoals": "high_danger_goals",
}
_TEXT = {"team", "situation", "name", "position"}


def _player_frame(raw: pl.DataFrame, mapping: dict[str, str]) -> pl.DataFrame:
    df = raw.select(list(mapping)).rename(mapping)
    ints = ["player_id", "season", "games_played", *(["shifts"] if "shifts" in df.columns else [])]
    df = df.with_columns([pl.col(c).cast(pl.Float64).round(0).cast(pl.Int64) for c in ints])
    floats = [c for c in df.columns if c not in _TEXT and c not in ints]
    # Counting stats are never null; only nullable derived columns keep nulls.
    nullable = {"game_score", "ixg"}
    return df.with_columns([pl.col(c).cast(pl.Float64).fill_null(0) if c not in nullable else pl.col(c).cast(pl.Float64)
                            for c in floats])


def skaters_frame(raw: pl.DataFrame) -> pl.DataFrame:
    return _player_frame(raw, SKATER_COLUMNS)


def goalies_frame(raw: pl.DataFrame) -> pl.DataFrame:
    return _player_frame(raw, GOALIE_COLUMNS)

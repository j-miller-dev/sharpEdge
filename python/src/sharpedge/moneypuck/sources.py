"""The only files we fetch: ones listed on https://moneypuck.com/data.htm."""
from __future__ import annotations

SHOTS_URL = "https://peter-tanner.com/moneypuck/downloads/shots_{season}.zip"
TEAM_GAMES_URL = "https://moneypuck.com/moneypuck/playerData/careers/gameByGame/all_teams.csv"

FIRST_SHOT_SEASON = 2007  # MoneyPuck shot files start with the 2007-08 season (season = start year)
FIRST_TEAM_SEASON = 2008  # all_teams.csv starts with 2008-09


def shots_url(season: int) -> str:
    return SHOTS_URL.format(season=season)

PLAYER_URL = "https://moneypuck.com/moneypuck/playerData/seasonSummary/{season}/regular/{kind}.csv"


def player_url(season: int, kind: str) -> str:
    """kind is 'skaters' or 'goalies'."""
    return PLAYER_URL.format(season=season, kind=kind)

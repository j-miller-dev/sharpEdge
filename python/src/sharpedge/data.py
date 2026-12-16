from __future__ import annotations

import polars as pl
import psycopg

from .backtest import regulation_frame

# Regular-season games with a MoneyPuck result for both teams. home_won uses the final score (OT/SO winner included);
# goals and ice_time come from MoneyPuck (goals exclude the shootout goal; ice_time > 3600 means extra time was played).
GAMES_SQL = """
SELECT g.id AS game_id, g.starts_at::date AS date, g.season, g.home_team_id AS home_id, g.away_team_id AS away_id,
       hm.goals_for AS home_goals, am.goals_for AS away_goals, hm.ice_time AS ice_time,
       hm.xg_for AS home_xg, am.xg_for AS away_xg,
       hm.score_venue_adj_xg_for AS home_xg_adj, am.score_venue_adj_xg_for AS away_xg_adj,
       (g.home_score > g.away_score) AS home_won
FROM games g
JOIN mp_team_games hm ON hm.nhl_game_id = g.id AND hm.situation = 'all' AND hm.is_home
JOIN mp_team_games am ON am.nhl_game_id = g.id AND am.situation = 'all' AND NOT am.is_home
WHERE g.game_type = 2 AND g.state IN ('OFF', 'FINAL') AND g.home_score IS NOT NULL AND g.home_score <> g.away_score
ORDER BY g.starts_at, g.id
"""


def load_games(conn: psycopg.Connection) -> pl.DataFrame:
    cur = conn.execute(GAMES_SQL)
    cols = [c.name for c in cur.description]
    df = pl.DataFrame(cur.fetchall(), schema=cols, orient="row")
    return regulation_frame(df.with_columns(pl.col("date").cast(pl.Date), pl.col("home_won").cast(pl.Boolean)))

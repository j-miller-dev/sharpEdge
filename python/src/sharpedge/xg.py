"""Expected-goals (xG) model fitted on our own NHL play-by-play shots.

Unit of analysis: an unblocked shot attempt (shot on goal, missed shot, goal), shootouts excluded. Blocked attempts are
used only as context (rebound/pace features), never as rows, to match how MoneyPuck defines xG.
Features come from the `shots` table only: location, shot type, strength state, empty net, and the time since the
shooting team's previous attempt (a rebound proxy). No shooter or goalie identity: that is a later, separate question,
because identity features need careful out-of-time handling.
"""
from __future__ import annotations

import numpy as np
import polars as pl

NET_X = 89.0

SHOTS_SQL = """
WITH ev AS (
  SELECT e.game_id, e.event_id, e.sort_order, e.period, e.seconds_into_period AS sec, e.type, e.team_id, e.x, e.y,
         LAG(e.type) OVER w AS prev_type, LAG(e.team_id) OVER w AS prev_team, LAG(e.x) OVER w AS prev_x, LAG(e.y) OVER w AS prev_y,
         LAG(e.period) OVER w AS prev_period, LAG(e.seconds_into_period) OVER w AS prev_sec,
         COALESCE(SUM((e.type = 'goal' AND e.team_id = g.home_team_id)::int) OVER (PARTITION BY e.game_id ORDER BY e.sort_order
                  ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) AS home_goals,
         COALESCE(SUM((e.type = 'goal' AND e.team_id <> g.home_team_id)::int) OVER (PARTITION BY e.game_id ORDER BY e.sort_order
                  ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) AS away_goals
  FROM play_events e JOIN games g ON g.id = e.game_id
  WINDOW w AS (PARTITION BY e.game_id ORDER BY e.sort_order)
), s AS (
  SELECT sh.game_id, sh.event_id, g.starts_at::date AS date, g.season, sh.period, sh.seconds_into_period AS sec,
         sh.team_id, (sh.team_id = g.home_team_id) AS is_home, sh.shooter_id, sh.goalie_id, sh.x, sh.y,
         COALESCE(sh.shot_type, 'unknown') AS shot_type, sh.outcome, sh.situation_code, sh.home_defending_side,
         sh.seconds_into_period - LAG(sh.seconds_into_period) OVER w AS dt_prev_team,
         LAG(sh.outcome) OVER w AS prev_outcome, LAG(sh.period) OVER w AS prev_period,
         ev.prev_type, ev.prev_team, ev.prev_x, ev.prev_y, ev.prev_period AS ev_prev_period, ev.prev_sec,
         COALESCE(ev.home_goals, 0) AS home_goals, COALESCE(ev.away_goals, 0) AS away_goals
  FROM shots sh JOIN games g ON g.id = sh.game_id
  LEFT JOIN ev ON ev.game_id = sh.game_id AND ev.event_id = sh.event_id
  WHERE g.game_type = 2 AND sh.period_type <> 'SO'
  WINDOW w AS (PARTITION BY sh.game_id, sh.team_id ORDER BY sh.period, sh.seconds_into_period, sh.event_id)
)
SELECT * FROM s WHERE outcome <> 'block' AND x IS NOT NULL AND y IS NOT NULL AND situation_code IS NOT NULL
ORDER BY date, game_id, event_id
"""

CAT = ["wrist", "slap", "snap", "backhand", "tip-in", "deflected", "wrap-around", "unknown"]
PREV_TYPES = ["faceoff", "shot-on-goal", "missed-shot", "blocked-shot", "giveaway", "takeaway", "hit", "stoppage", "penalty", "goal"]
BASE_FEATURES = ["dist", "angle", "abs_y", "x_n", "log_dist", "empty_net", "skater_diff", "own_skaters", "opp_skaters",
            "rebound", "dt_prev", "period", "sec_in_period", "behind_net", *[f"type_{c}" for c in CAT]]
EVENT_FEATURES = ["dt_any", "prev_same_team", "prev_x_n", "prev_y_n", "prev_known", "dist_moved", "speed", "rush", "lateral_shift",
                  "score_diff", *[f"prev_{c}" for c in PREV_TYPES], "prev_other"]
FEATURES = BASE_FEATURES + EVENT_FEATURES


def load_shots(conn) -> pl.DataFrame:
    cur = conn.execute(SHOTS_SQL)
    df = pl.DataFrame(cur.fetchall(), schema=[c.name for c in cur.description], orient="row")
    return df.with_columns(pl.col("date").cast(pl.Date))


def featurize(df: pl.DataFrame) -> pl.DataFrame:
    """Add model features. Coordinates are flipped so every shot attacks the +x net at (89, 0)."""
    sit = df["situation_code"].to_list()
    is_home = df["is_home"].to_numpy()
    away_g, away_s, home_s, home_g = (np.array([int(c[i]) for c in sit]) for i in range(4))
    own_s, opp_s = np.where(is_home, home_s, away_s), np.where(is_home, away_s, home_s)
    opp_g = np.where(is_home, away_g, home_g)
    defend_left = (df["home_defending_side"].to_numpy() == "left")
    attacks_pos = np.where(is_home, defend_left, ~defend_left)
    sign = np.where(attacks_pos, 1.0, -1.0)
    x_n, y_n = df["x"].to_numpy() * sign, df["y"].to_numpy() * sign
    dx, dy = NET_X - x_n, y_n
    dist = np.hypot(dx, dy)
    angle = np.degrees(np.arctan2(np.abs(dy), dx))   # 0 = straight on, >90 = behind goal line
    dt = df["dt_prev_team"].fill_null(999).to_numpy().astype(float)
    same_period = (df["prev_period"].fill_null(-1).to_numpy() == df["period"].to_numpy())
    dt = np.where(same_period, dt, 999.0)
    type_cols = {f"type_{c}": (df["shot_type"].to_numpy() == c).astype(float) for c in CAT}
    known = np.isin(df["shot_type"].to_numpy(), CAT)
    type_cols["type_unknown"] = np.where(known, type_cols["type_unknown"], 1.0)
    # --- last-event features (any play-by-play event immediately before the shot) ---
    has_prev = df["prev_type"].is_not_null().to_numpy()
    px = df["prev_x"].fill_null(0).to_numpy().astype(float) * sign
    py = df["prev_y"].fill_null(0).to_numpy().astype(float) * sign
    prev_known = has_prev & df["prev_x"].is_not_null().to_numpy()
    dt_any = (df["sec"].to_numpy() - df["prev_sec"].fill_null(0).to_numpy()).astype(float)
    dt_any = np.where(has_prev & (df["ev_prev_period"].fill_null(-1).to_numpy() == df["period"].to_numpy()), dt_any, 999.0)
    moved = np.where(prev_known, np.hypot(x_n - px, y_n - py), 0.0)
    prev_type = df["prev_type"].fill_null("none").to_numpy()
    shotlike = np.isin(prev_type, ["shot-on-goal", "missed-shot", "blocked-shot", "goal"])
    own_prev = df["prev_team"].fill_null(-1).to_numpy() == df["team_id"].to_numpy()
    rush = (prev_known & (dt_any <= 4) & (px <= 25) & ~shotlike & (prev_type != "faceoff")).astype(float)
    lateral = np.where(prev_known & shotlike & own_prev & (dt_any <= 3), np.abs(y_n - py), 0.0)
    home_g, away_g_ = df["home_goals"].to_numpy(), df["away_goals"].to_numpy()
    score_diff = np.clip(np.where(is_home, home_g - away_g_, away_g_ - home_g), -3, 3).astype(float)
    prev_cols = {f"prev_{c}": (prev_type == c).astype(float) for c in PREV_TYPES}
    prev_cols["prev_other"] = (~np.isin(prev_type, PREV_TYPES)).astype(float)
    event_cols = {"dt_any": np.minimum(dt_any, 60.0), "prev_same_team": own_prev.astype(float), "prev_x_n": px, "prev_y_n": py,
                  "prev_known": prev_known.astype(float), "dist_moved": moved, "speed": moved / np.maximum(np.minimum(dt_any, 60.0), 1.0),
                  "rush": rush, "lateral_shift": lateral, "score_diff": score_diff, **prev_cols}
    return df.with_columns(
        *[pl.Series(k, v) for k, v in event_cols.items()],
        pl.Series("dist", dist), pl.Series("angle", angle), pl.Series("abs_y", np.abs(dy)), pl.Series("x_n", x_n),
        pl.Series("log_dist", np.log1p(dist)), pl.Series("empty_net", (opp_g == 0).astype(float)),
        pl.Series("skater_diff", (own_s - opp_s).astype(float)), pl.Series("own_skaters", own_s.astype(float)),
        pl.Series("opp_skaters", opp_s.astype(float)), pl.Series("rebound", (dt <= 3).astype(float)),
        pl.Series("dt_prev", np.minimum(dt, 60.0)), pl.Series("period", np.minimum(df["period"].to_numpy(), 4).astype(float)),
        pl.Series("sec_in_period", df["sec"].to_numpy().astype(float)), pl.Series("behind_net", (dx <= 0).astype(float)),
        pl.Series("goal", (df["outcome"].to_numpy() == "goal").astype(int)),
        *[pl.Series(k, v) for k, v in type_cols.items()],
    )


def matrix(df: pl.DataFrame, features: list[str] | None = None) -> np.ndarray:
    return df.select(features or FEATURES).to_numpy().astype(float)


def fit_logistic(X, y, C: float = 1.0):
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    return make_pipeline(StandardScaler(), LogisticRegression(C=C, max_iter=2000)).fit(X, y)


def fit_boosted(X, y, **kw):
    from sklearn.ensemble import HistGradientBoostingClassifier
    params = dict(max_iter=300, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=200, l2_regularization=1.0, random_state=0)
    params.update(kw)
    return HistGradientBoostingClassifier(**params).fit(X, y)


def score(y, p) -> dict:
    """Log loss, Brier, AUC and calibration slope-ish summaries (sum p / sum y)."""
    from sklearn.metrics import log_loss, roc_auc_score
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return {"n": int(len(y)), "log_loss": float(log_loss(y, p)), "brier": float(np.mean((p - y) ** 2)),
            "auc": float(roc_auc_score(y, p)), "sum_p_over_goals": float(p.sum() / max(y.sum(), 1))}


def calibration_table(y, p, bins: int = 10) -> list[dict]:
    edges = np.quantile(p, np.linspace(0, 1, bins + 1))
    which = np.clip(np.searchsorted(edges, p, side="right") - 1, 0, bins - 1)
    return [{"bin": b, "n": int((which == b).sum()), "mean_p": float(p[which == b].mean()), "rate": float(y[which == b].mean())}
            for b in range(bins) if (which == b).any()]


TRAIN_END = "2025-07-01"      # train on the 2024-25 season only; later seasons are scored out of sample
MP_JOIN_SQL = """
SELECT m.nhl_game_id AS game_id, m.shooter_id, m.game_seconds, m.xg AS mp_xg, m.goal AS mp_goal
FROM mp_shots m WHERE m.season = ANY(%s) AND m.shooter_id IS NOT NULL
"""


def cross_fitted(df: pl.DataFrame, folds: int = 4, **kw) -> np.ndarray:
    """Out-of-fold probabilities for rows with fold = contiguous blocks of games (no game is split across folds)."""
    X, y = matrix(df), df["goal"].to_numpy()
    games = df["game_id"].to_numpy()
    order = np.unique(games)                      # ids ascend with date within a season
    fold_of = {g: min(i * folds // len(order), folds - 1) for i, g in enumerate(order)}
    f = np.array([fold_of[g] for g in games])
    p = np.zeros(len(y))
    for k in range(folds):
        m = fit_boosted(X[f != k], y[f != k], **kw)
        p[f == k] = m.predict_proba(X[f == k])[:, 1]
    return p


def compare_moneypuck(conn, df: pl.DataFrame, p: np.ndarray, mp_seasons: list[int]) -> dict:
    """Score our xG and MoneyPuck's on the shots that match one-to-one on (game, shooter, game second)."""
    cur = conn.execute(MP_JOIN_SQL, (mp_seasons,))
    mp = pl.DataFrame(cur.fetchall(), schema=[c.name for c in cur.description], orient="row")
    mine = df.with_columns(pl.Series("p", p),
                           ((pl.col("period") - 1) * 1200 + pl.col("sec_in_period")).cast(pl.Int64).alias("game_seconds"))
    key = ["game_id", "shooter_id", "game_seconds"]
    mp = mp.with_columns(pl.col("game_seconds").cast(pl.Int64), pl.col("game_id").cast(pl.Int64), pl.col("shooter_id").cast(pl.Int64))
    mine = mine.with_columns(pl.col("game_id").cast(pl.Int64), pl.col("shooter_id").cast(pl.Int64))
    a = mine.group_by(key).agg(pl.len().alias("n_a"), pl.col("p").first(), pl.col("goal").first())
    b = mp.group_by(key).agg(pl.len().alias("n_b"), pl.col("mp_xg").first())
    j = a.join(b, on=key).filter((pl.col("n_a") == 1) & (pl.col("n_b") == 1)).drop_nulls("mp_xg")
    y = j["goal"].to_numpy()
    return {"matched": j.height, "ours_total": int(mine.height), "mp_total": int(mp.height),
            "ours": score(y, j["p"].to_numpy()), "moneypuck": score(y, j["mp_xg"].to_numpy()),
            "corr": float(np.corrcoef(j["p"].to_numpy(), j["mp_xg"].to_numpy())[0, 1])}


# ---- shooter and goalie quality (walk-forward, empirical-Bayes shrunk) ----

IDENTITY_FEATURES = ["shooter_ratio", "shooter_log_n", "goalie_ratio", "goalie_log_n"]


def identity_features(df: pl.DataFrame, base_p: np.ndarray, m_shooter: float = 20.0, m_goalie: float = 40.0) -> pl.DataFrame:
    """Add shooter finishing and goalie stopping ratios using only shots on strictly earlier dates.

    shooter_ratio = (goals + m) / (expected goals + m) over the shooter's earlier attempts (>1 = finishes above model).
    goalie_ratio  = (goals against + m) / (expected goals against + m) over earlier shots on goal (>1 = stops fewer than expected).
    `base_p` is an identity-free xG for every row, so the ratios measure what shot quality does not explain.
    Both pull toward 1 with weight m (in expected-goal units) so thin histories carry little signal."""
    date_i = df["date"].to_numpy().astype("datetime64[D]").astype(int)
    shooter = df["shooter_id"].fill_null(-1).to_numpy()
    goalie = df["goalie_id"].fill_null(-1).to_numpy()
    goal = df["goal"].to_numpy().astype(float)
    on_goal = np.isin(df["outcome"].to_numpy(), ["goal", "save"])
    empty = df["empty_net"].to_numpy() == 1
    n = len(df)
    sr, sn, gr, gn = np.ones(n), np.zeros(n), np.ones(n), np.zeros(n)
    S: dict = {}   # shooter -> [goals, xg, n]
    G: dict = {}   # goalie  -> [goals, xg, n]
    i = 0
    while i < n:
        j = i
        while j < n and date_i[j] == date_i[i]:
            j += 1
        for r in range(i, j):                      # read state first: only earlier dates are visible
            s = S.get(shooter[r])
            if s is not None:
                sr[r], sn[r] = (s[0] + m_shooter) / (s[1] + m_shooter), s[2]
            g = G.get(goalie[r])
            if g is not None and not empty[r]:
                gr[r], gn[r] = (g[0] + m_goalie) / (g[1] + m_goalie), g[2]
        for r in range(i, j):
            if shooter[r] != -1:
                s = S.setdefault(shooter[r], [0.0, 0.0, 0])
                s[0] += goal[r]; s[1] += base_p[r]; s[2] += 1
            if goalie[r] != -1 and on_goal[r] and not empty[r]:
                g = G.setdefault(goalie[r], [0.0, 0.0, 0])
                g[0] += goal[r]; g[1] += base_p[r]; g[2] += 1
        i = j
    return df.with_columns(pl.Series("shooter_ratio", sr), pl.Series("shooter_log_n", np.log1p(sn)),
                           pl.Series("goalie_ratio", gr), pl.Series("goalie_log_n", np.log1p(gn)))


def _logit(p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def offset_matrix(df: pl.DataFrame) -> np.ndarray:
    return np.column_stack([np.log(df["shooter_ratio"].to_numpy()), np.log(df["goalie_ratio"].to_numpy())])


def fit_offset(df: pl.DataFrame, base_p: np.ndarray, iters: int = 30) -> np.ndarray:
    """Low-capacity second stage: logit p = logit(base) + b1*log(shooter_ratio) + b2*log(goalie_ratio), fitted by Newton.
    A boosted second stage with the same inputs did no better and extrapolated badly on cumulative counts."""
    Z, off, y = offset_matrix(df), _logit(base_p), df["goal"].to_numpy().astype(float)
    b = np.zeros(Z.shape[1])
    for _ in range(iters):
        p = 1 / (1 + np.exp(-(off + Z @ b)))
        W = p * (1 - p)
        b += np.linalg.solve((Z * W[:, None]).T @ Z + 1e-6 * np.eye(Z.shape[1]), Z.T @ (y - p))
    return b


def apply_offset(df: pl.DataFrame, base_p: np.ndarray, b: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-(_logit(base_p) + offset_matrix(df) @ b)))

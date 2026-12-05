"""Walk-forward backtest. A game is only ever predicted by a model fitted on games from strictly earlier dates."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import polars as pl

from . import metrics
from .models.poisson import Params, PoissonModel

REFIT_DAYS = 7


def regulation_frame(games: pl.DataFrame) -> pl.DataFrame:
    """Expected columns: game_id, date, season, home_id, away_id, home_goals, away_goals (MoneyPuck, no shootout goal),
    ice_time (seconds, > 3600 means extra time was played), home_won (final result incl. OT/SO).
    Adds regulation goals and a home_won_extra flag."""
    ot = pl.col("ice_time") > 3600
    reg = pl.min_horizontal("home_goals", "away_goals")
    return games.with_columns(
        pl.when(ot).then(reg).otherwise(pl.col("home_goals")).alias("reg_home"),
        pl.when(ot).then(reg).otherwise(pl.col("away_goals")).alias("reg_away"),
        pl.when(ot).then(pl.col("home_won").cast(pl.Float64)).otherwise(None).alias("home_won_extra"),
    )


@dataclass
class Result:
    preds: pl.DataFrame      # one row per evaluated game: game_id, date, p, baseline_p, y
    brier: float
    log_loss: float
    baseline_brier: float
    baseline_log_loss: float
    calibration: list


def walk_forward(games: pl.DataFrame, start, end, params: Params, min_train_games: int = 500) -> Result:
    """Predict every game with date in [start, end]. Refit every REFIT_DAYS using only earlier games."""
    g = games.sort("date", "game_id")
    dates = g["date"].to_numpy()
    d_int = dates.astype("datetime64[D]").astype(int)
    home, away = g["home_id"].to_numpy(), g["away_id"].to_numpy()
    rh, ra = g["reg_home"].to_numpy(), g["reg_away"].to_numpy()
    won, extra = g["home_won"].to_numpy().astype(float), g["home_won_extra"].to_numpy().astype(float)

    s, e = np.datetime64(start, "D").astype(int), np.datetime64(end, "D").astype(int)
    test_idx = np.where((d_int >= s) & (d_int <= e))[0]
    p = np.full(len(g), np.nan)
    base = np.full(len(g), np.nan)

    block_start = None
    model = None
    for i in test_idx:
        if block_start is None or d_int[i] >= block_start + REFIT_DAYS:
            block_start = d_int[i]
            tr = np.where(d_int < block_start)[0]           # strictly earlier dates: no leakage
            if len(tr) < min_train_games:
                model = None
            else:
                model = PoissonModel(params).fit(home[tr], away[tr], rh[tr], ra[tr], block_start - d_int[tr], extra[tr])
                base_rate = float(won[tr].mean())
        if model is None:
            continue
        p[i] = model.outcome_probs(home[i], away[i])["home_win"]
        base[i] = base_rate

    ok = ~np.isnan(p)
    y = won[ok]
    preds = pl.DataFrame({"game_id": g["game_id"].to_numpy()[ok], "date": dates[ok], "p": p[ok], "baseline_p": base[ok], "y": y})
    return Result(preds, metrics.brier(p[ok], y), metrics.log_loss(p[ok], y), metrics.brier(base[ok], y),
                  metrics.log_loss(base[ok], y), metrics.reliability(p[ok], y))

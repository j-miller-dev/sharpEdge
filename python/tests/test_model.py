import datetime as dt

import numpy as np
import polars as pl
import pytest

from sharpedge import metrics
from sharpedge.backtest import regulation_frame, walk_forward
from sharpedge.models.poisson import Params, PoissonModel


def simulate(n_games=6000, teams=10, seed=7):
    rng = np.random.default_rng(seed)
    att = rng.normal(0, 0.15, teams)
    dfn = rng.normal(0, 0.15, teams)
    mu, home = 0.95, 0.12
    h = rng.integers(0, teams, n_games)
    a = (h + rng.integers(1, teams, n_games)) % teams
    lh = np.exp(mu + home + att[h] - dfn[a])
    la = np.exp(mu + att[a] - dfn[h])
    return att, dfn, mu, home, h, a, rng.poisson(lh), rng.poisson(la)


def test_fit_recovers_known_strengths():
    att, dfn, mu, home, h, a, hg, ag = simulate()
    m = PoissonModel(Params(half_life_days=None, ridge=0.5)).fit(h, a, hg, ag, np.zeros(len(h)))
    assert m.home == pytest.approx(home, abs=0.04)
    fitted = np.array([m.att[t] for t in range(10)])
    assert np.corrcoef(fitted - fitted.mean(), att - att.mean())[0, 1] > 0.95


def test_probabilities_are_coherent():
    _, _, _, _, h, a, hg, ag = simulate(2000)
    m = PoissonModel().fit(h, a, hg, ag, np.zeros(len(h)))
    o = m.outcome_probs(0, 1)
    assert o["home_reg"] + o["tie"] + o["away_reg"] == pytest.approx(1.0, abs=1e-9)
    assert 0 < o["home_win"] < 1
    assert o["home_win"] == pytest.approx(o["home_reg"] + o["tie"] * m.p_home_extra)
    # Unseen team gets a finite, average-strength prediction.
    assert 0 < m.outcome_probs(0, 999)["home_win"] < 1


def test_recency_weighting_prefers_recent_games():
    # Team 0 was strong long ago and weak recently.
    rng = np.random.default_rng(1)
    n = 3000
    h = rng.integers(0, 4, n)
    a = (h + rng.integers(1, 4, n)) % 4
    age = np.linspace(2000, 0, n)
    boost = np.where(age > 1000, 0.5, -0.5)
    hg = rng.poisson(np.exp(0.9 + np.where(h == 0, boost, 0)))
    ag = rng.poisson(np.exp(0.9 + np.where(a == 0, boost, 0)))
    flat = PoissonModel(Params(None, 1.0)).fit(h, a, hg, ag, age)
    recent = PoissonModel(Params(200.0, 1.0)).fit(h, a, hg, ag, age)
    assert recent.att[0] < flat.att[0] - 0.2


def games_frame(n_days=400, per_day=6, teams=12, seed=3):
    rng = np.random.default_rng(seed)
    rows, gid = [], 0
    base = dt.date(2020, 1, 1)
    for d in range(n_days):
        for _ in range(per_day):
            h = int(rng.integers(0, teams)); a = int((h + rng.integers(1, teams)) % teams)
            hg, ag = int(rng.poisson(3.1)), int(rng.poisson(2.8))
            ot = hg == ag
            if ot:
                hw = bool(rng.random() < 0.52); hgf, agf = hg + hw, ag + (not hw)
            else:
                hw = hg > ag
            rows.append((gid, base + dt.timedelta(days=d), 2020, h, a, hg, ag, 3900.0 if ot else 3600.0, hw))
            gid += 1
    df = pl.DataFrame(rows, schema=["game_id", "date", "season", "home_id", "away_id", "home_goals", "away_goals", "ice_time", "home_won"], orient="row")
    return regulation_frame(df)


def test_regulation_frame_handles_overtime():
    df = pl.DataFrame({"game_id": [1, 2, 3], "date": [dt.date(2024, 1, 1)] * 3, "season": [2023] * 3, "home_id": [1] * 3, "away_id": [2] * 3,
                       "home_goals": [4, 3, 2], "away_goals": [1, 2, 2], "ice_time": [3600.0, 3900.0, 3900.0],
                       "home_won": [True, True, False]})
    r = regulation_frame(df)
    assert r["reg_home"].to_list() == [4, 2, 2] and r["reg_away"].to_list() == [1, 2, 2]  # OT winner's goal removed
    assert r["home_won_extra"].to_list()[0] is None and r["home_won_extra"].to_list()[1:] == [1.0, 0.0]


def test_walk_forward_has_no_lookahead():
    games = games_frame()
    start, end = dt.date(2020, 9, 1), dt.date(2020, 12, 31)
    first = walk_forward(games, start, end, Params(365, 10))

    # Corrupt every result from the start of the test window onward: predictions for the first week must not move,
    # because they may only use games from earlier dates.
    corrupted = games.with_columns(
        pl.when(pl.col("date") >= start).then(99).otherwise(pl.col("reg_home")).alias("reg_home"),
        pl.when(pl.col("date") >= start).then(0).otherwise(pl.col("reg_away")).alias("reg_away"))
    second = walk_forward(corrupted, start, end, Params(365, 10))

    week = first.preds.filter(pl.col("date") < start + dt.timedelta(days=7))
    week2 = second.preds.filter(pl.col("date") < start + dt.timedelta(days=7))
    assert week.height > 20
    assert week["p"].to_list() == week2["p"].to_list()


def test_walk_forward_beats_nothing_on_noise_but_stays_sane():
    games = games_frame()
    r = walk_forward(games, dt.date(2020, 9, 1), dt.date(2020, 12, 31), Params(365, 10))
    assert r.preds.height > 400
    assert r.preds["p"].is_between(0.2, 0.8).all()
    # On pure noise a good model should be about as good as the constant baseline, not wildly worse.
    assert r.brier < r.baseline_brier + 0.01


def test_metrics():
    assert metrics.brier([1, 0], [1, 0]) == 0
    assert metrics.brier([0.5, 0.5], [1, 0]) == pytest.approx(0.25)
    assert metrics.log_loss([0.5], [1]) == pytest.approx(np.log(2))
    rel = metrics.reliability([0.1, 0.12, 0.9], [0, 0, 1])
    assert sum(b["n"] for b in rel) == 3


def test_xg_blend_uses_xg_and_zero_weight_matches_goals_only():
    from sharpedge.backtest import XgBlend
    att, dfn, mu, home, h, a, hg, ag = simulate(4000, seed=3)
    n = len(h)
    rng = np.random.default_rng(5)
    lh = np.exp(mu + home + att[h] - dfn[a]); la = np.exp(mu + att[a] - dfn[h])
    df = pl.DataFrame({"game_id": np.arange(n), "date": [dt.date(2024, 1, 1) + dt.timedelta(days=int(i // 10)) for i in range(n)],
                       "season": 2024, "home_id": h, "away_id": a, "home_goals": hg, "away_goals": ag, "ice_time": 3600.0,
                       "home_won": hg > ag, "home_xg": lh * np.exp(rng.normal(0, 0.05, n)), "away_xg": la * np.exp(rng.normal(0, 0.05, n)),
                       "home_xg_adj": lh, "away_xg_adj": la}).filter(pl.col("home_goals") != pl.col("away_goals"))
    df = regulation_frame(df)
    start, end = dt.date(2024, 9, 1), dt.date(2025, 6, 1)
    p = Params(None, 5.0)
    r0 = walk_forward(df, start, end, p)
    rz = walk_forward(df, start, end, p, xg=XgBlend(weight=0.0))
    assert r0.preds["p"].to_list() == rz.preds["p"].to_list()
    r1 = walk_forward(df, start, end, p, xg=XgBlend(weight=1.0, kind="adj", half_life_days=None))
    assert r1.preds.height == r0.preds.height and r1.preds["p"].to_list() != r0.preds["p"].to_list()
    # xG here is noiseless expected goals, so a model fitted on it should score at least as well as one fitted on goals
    assert r1.log_loss <= r0.log_loss + 1e-3

import datetime as dt

import numpy as np
import polars as pl

from sharpedge import xg


def frame(**over):
    base = dict(game_id=[1, 1, 1], event_id=[1, 2, 3], date=[dt.date(2025, 1, 1)] * 3, season=[20242025] * 3, period=[1, 1, 1],
                sec=[100, 102, 500], team_id=[10, 10, 20], is_home=[True, True, False], shooter_id=[1, 1, 2], goalie_id=[9, 9, 8],
                x=[-69, -85, 69], y=[0, 5, -3], shot_type=["wrist", "tip-in", "weird"], outcome=["save", "goal", "miss"],
                situation_code=["1551", "1551", "1560"], home_defending_side=["right", "right", "right"],
                dt_prev_team=[None, 2, None], prev_outcome=[None, "save", None], prev_period=[None, 1, None],
                prev_type=["faceoff", "shot-on-goal", "giveaway"], prev_team=[20, 10, 10], prev_x=[0, -69, 40], prev_y=[0, 0, 10],
                ev_prev_period=[1, 1, 1], prev_sec=[100, 100, 498], home_goals=[0, 0, 1], away_goals=[0, 0, 0])
    base.update(over)
    return pl.DataFrame(base)


def test_coordinates_are_flipped_to_one_net():
    f = xg.featurize(frame())
    # home defends right, so home shoots at the left net (x<0, flipped) and away shoots at the right net (x>0)
    assert f["x_n"].to_list() == [69.0, 85.0, 69.0]
    assert abs(f["dist"][0] - 20.0) < 1e-9
    assert abs(f["dist"][1] - np.hypot(4, 5)) < 1e-9
    assert f["angle"][0] == 0.0


def test_rebound_empty_net_and_unknown_type():
    f = xg.featurize(frame())
    assert f["rebound"].to_list() == [0.0, 1.0, 0.0]
    assert f["empty_net"].to_list() == [0.0, 0.0, 1.0]   # "1560": home goalie digit is 0
    assert f["type_unknown"][2] == 1.0 and f["type_wrist"][0] == 1.0
    assert f["goal"].to_list() == [0, 1, 0]


def test_strength_state_from_situation_code():
    f = xg.featurize(frame(situation_code=["1451", "1451", "1560"]))
    # home shooter: code digits are away goalie, away skaters, home skaters, home goalie
    assert f["skater_diff"].to_list() == [1.0, 1.0, -1.0]   # home 5 v away 4; home 5 v away 4; away shooter 5 v 6
    assert f["own_skaters"].to_list() == [5.0, 5.0, 5.0]


def test_score_metrics_and_calibration_are_sane():
    rng = np.random.default_rng(0)
    p = rng.uniform(0.01, 0.4, 20000)
    y = (rng.random(20000) < p).astype(int)
    s = xg.score(y, p)
    assert s["auc"] > 0.6 and 0.9 < s["sum_p_over_goals"] < 1.1
    tab = xg.calibration_table(y, p)
    assert all(abs(r["mean_p"] - r["rate"]) < 0.04 for r in tab)


def test_last_event_features():
    f = xg.featurize(frame())
    assert f["prev_faceoff"].to_list() == [1.0, 0.0, 0.0] and f["prev_shot-on-goal"][1] == 1.0 and f["prev_giveaway"][2] == 1.0
    assert f["prev_same_team"].to_list() == [0.0, 1.0, 0.0]
    assert f["dt_any"].to_list() == [0.0, 2.0, 2.0]
    assert f["lateral_shift"][1] == 5.0 and f["lateral_shift"][0] == 0.0     # rebound from y=0 to y=5, normalised
    assert f["rush"].to_list() == [0.0, 0.0, 0.0]                              # faceoff / shot / prev in offensive zone
    assert f["score_diff"].to_list() == [0.0, 0.0, -1.0]                       # away shooter, home already scored once


def _identity_frame():
    d1, d2 = dt.date(2025, 1, 1), dt.date(2025, 1, 2)
    return pl.DataFrame(dict(date=[d1, d1, d2, d2], shooter_id=[1, 1, 1, 2], goalie_id=[9, 9, 9, 9], goal=[1, 0, 0, 0],
                             outcome=["goal", "save", "save", "miss"], empty_net=[0.0] * 4))


def test_identity_features_use_only_earlier_dates():
    df = _identity_frame()
    base = np.full(4, 0.1)
    f = xg.identity_features(df, base, m_shooter=1.0, m_goalie=1.0)
    # day-1 shots see no history; same-day results must not leak into each other
    assert f["shooter_ratio"][:2].to_list() == [1.0, 1.0] and f["goalie_ratio"][:2].to_list() == [1.0, 1.0]
    # day 2, shooter 1: 1 goal from 0.2 expected -> (1+1)/(0.2+1)
    assert abs(f["shooter_ratio"][2] - 2 / 1.2) < 1e-9 and f["shooter_ratio"][3] == 1.0   # shooter 2 is new
    # goalie: 1 goal against from 0.2 expected on-goal xG
    assert abs(f["goalie_ratio"][3] - 2 / 1.2) < 1e-9
    # changing a day-2 outcome cannot change day-2 features
    df2 = df.with_columns(pl.Series("goal", [1, 0, 1, 1]))
    f2 = xg.identity_features(df2, base, 1.0, 1.0)
    assert f2["shooter_ratio"].to_list() == f["shooter_ratio"].to_list()


def test_offset_recovers_known_slope():
    rng = np.random.default_rng(1)
    n = 60000
    base = rng.uniform(0.02, 0.3, n)
    sr, gr = np.exp(rng.normal(0, 0.2, n)), np.exp(rng.normal(0, 0.2, n))
    p = 1 / (1 + np.exp(-(np.log(base / (1 - base)) + 1.5 * np.log(sr))))
    df = pl.DataFrame(dict(shooter_ratio=sr, goalie_ratio=gr, goal=(rng.random(n) < p).astype(int)))
    b = xg.fit_offset(df, base)
    assert abs(b[0] - 1.5) < 0.2 and abs(b[1]) < 0.2

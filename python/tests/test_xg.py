import datetime as dt

import numpy as np
import polars as pl

from sharpedge import xg


def frame(**over):
    base = dict(game_id=[1, 1, 1], event_id=[1, 2, 3], date=[dt.date(2025, 1, 1)] * 3, season=[20242025] * 3, period=[1, 1, 1],
                sec=[100, 102, 500], team_id=[10, 10, 20], is_home=[True, True, False], shooter_id=[1, 1, 2], goalie_id=[9, 9, 8],
                x=[-69, -85, 69], y=[0, 5, -3], shot_type=["wrist", "tip-in", "weird"], outcome=["save", "goal", "miss"],
                situation_code=["1551", "1551", "1560"], home_defending_side=["right", "right", "right"],
                dt_prev_team=[None, 2, None], prev_outcome=[None, "save", None], prev_period=[None, 1, None])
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

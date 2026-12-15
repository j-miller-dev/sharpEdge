import datetime as dt

import numpy as np
import polars as pl
import pytest

from sharpedge import props
from sharpedge.props import PropSpec
from sharpedge.props_calibrate import expected_counts, moment_estimates


def synthetic_league(n_games=6000, toi_sd=2.5, k=6.0, game_sd=0.10, team_sd=0.12, seed=1):
    """Two teams of 12 skaters with known rates, simulated by the Rust engine with known variance parameters."""
    rates = np.tile(np.linspace(3.0, 11.0, 12), 2)
    toi_mean = np.tile(np.linspace(13.0, 21.0, 12), 2)
    specs = [PropSpec(r, t, toi_sd, k, team=i // 12) for i, (r, t) in enumerate(zip(rates, toi_mean))]
    x = props.simulate_game(specs, n_games, seed, game_sd=game_sd, team_sd=team_sd)
    lam_one = rates * toi_mean / 60
    game_id = np.repeat(np.arange(n_games), 24)
    team = np.tile(np.repeat([0, 1], 12), n_games)
    return dict(game_id=game_id, team_id=team, is_home=team == 0, lam=np.tile(lam_one, n_games), x=x.reshape(-1).astype(float),
                toi=np.tile(toi_mean, n_games), toi_hat=np.tile(toi_mean, n_games))


def test_moments_recover_known_parameters():
    d = synthetic_league()
    # lam (the *expected* count) uses E[toi]; the true toi varies, but toi_hat is the mean.
    rng = np.random.default_rng(3)
    d["toi"] = d["toi_hat"] * (1 + 2.5 / d["toi_hat"] * rng.standard_normal(len(d["toi"])))  # realised minutes with the true cv
    est = moment_estimates(**d)
    assert est.game_sd == pytest.approx(0.10, abs=0.03)
    assert est.team_sd == pytest.approx(0.12, abs=0.04)
    assert est.dispersion == pytest.approx(6.0, rel=0.35)
    assert 0.10 < est.toi_cv < 0.18


def test_no_shared_factor_gives_zero_game_and_team_sd():
    d = synthetic_league(game_sd=0.0, team_sd=0.0, k=float("inf"), toi_sd=0.0, n_games=4000)
    est = moment_estimates(**d)
    assert est.game_sd < 0.03 and est.team_sd < 0.03
    assert est.dispersion > 30 or est.dispersion == float("inf")


def test_bootstrap_interval_contains_truth():
    d = synthetic_league(n_games=3000)
    est, ci = moment_estimates(**d, bootstrap=100)
    lo, hi = ci["team_sd"]
    assert lo <= 0.12 + 0.03 and hi >= 0.12 - 0.03 and lo < hi


def logs(n_games=60, rate=0.2, seed=0):
    """One player, constant true rate per minute, a game every day."""
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n_games):
        toi = 18.0
        rows.append((i, dt.date(2025, 10, 1) + dt.timedelta(days=i), 2025, 1, 1, True, "F", toi, int(rng.poisson(rate * toi)), 0, 0, 0))
    # background players so the league prior exists
    for i in range(n_games):
        rows.append((i, dt.date(2025, 10, 1) + dt.timedelta(days=i), 2025, 2, 1, True, "F", 15.0, int(rng.poisson(0.18 * 15)), 0, 0, 0))
    return pl.DataFrame(rows, schema=["game_id", "date", "season", "player_id", "team_id", "is_home", "pos", "toi", "shots", "goals", "assists", "points"], orient="row")


def test_expected_counts_use_only_earlier_games():
    df = logs()
    base = expected_counts(df, "shots")
    # Change a player's shot count in game 40 enormously: predictions for games 0..40 must not move.
    changed = df.with_columns(pl.when((pl.col("game_id") == 40) & (pl.col("player_id") == 1)).then(500).otherwise(pl.col("shots")).alias("shots"))
    after = expected_counts(changed, "shots")
    a = base.filter(pl.col("player_id") == 1).sort("game_id")["lam"].to_numpy()
    b = after.filter(pl.col("player_id") == 1).sort("game_id")["lam"].to_numpy()
    assert np.array_equal(a[:41], b[:41], equal_nan=True)
    assert not np.array_equal(a[41:], b[41:], equal_nan=True)


def test_expected_counts_converge_to_the_true_rate_and_skip_new_players():
    est = expected_counts(logs(n_games=300), "shots").filter(pl.col("player_id") == 1).sort("game_id")
    assert est["lam"][:10].is_null().all()   # fewer than 10 prior games: a real null, so drop_nulls removes it
    assert est["lam"].drop_nulls().is_nan().sum() == 0
    assert est.drop_nulls("lam").height == est.height - 10
    assert np.nanmean(est["lam"].to_numpy()[100:]) == pytest.approx(0.2 * 18, rel=0.08)


def test_calibrated_engine_beats_poisson_on_overdispersed_data():
    from sharpedge.props_calibrate import evaluate

    train, test = synthetic_league(seed=1), synthetic_league(seed=2)
    rng = np.random.default_rng(5)
    for d in (train, test):
        d["toi"] = d["toi_hat"] * (1 + 2.5 / d["toi_hat"] * rng.standard_normal(len(d["toi"])))
    est = moment_estimates(**train)
    ev = evaluate(test["x"], test["lam"], test["toi_hat"], est.as_params(), "shots", n_sims=200_000)
    m = ev["models"]
    assert m["calibrated"]["mean_logscore"] > m["poisson"]["mean_logscore"]
    assert m["calibrated"]["mean_logscore"] > m["placeholder"]["mean_logscore"] - 1e-3
    assert ev["mean_ratio"] == pytest.approx(1.0, abs=0.02)
    assert set(ev["lines"]) == {0.5, 1.5, 2.5, 3.5, 4.5}


def test_degenerate_window_raises_clear_error():
    import numpy as np
    import pytest
    from sharpedge import props_calibrate as pc
    with pytest.raises(ValueError, match="not enough rated"):
        pc._from_sums(np.zeros((1, 8)))

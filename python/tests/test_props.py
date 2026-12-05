import numpy as np
import pytest
from scipy import stats

from sharpedge import props
from sharpedge.props import PropSpec

N = 2_000_000


def within(p_hat, p, n, z=4.5):
    return abs(p_hat - p) < z * np.sqrt(p * (1 - p) / n)


def test_poisson_matches_exact_probabilities():
    spec = PropSpec(rate_per60=9.0, toi_mean=20.0)  # lambda = 3
    x = props.simulate(spec, N, seed=1)
    for line in (1.5, 2.5, 3.5, 4.5):
        over, _, _ = props.prob_over(x, line)
        assert within(over, stats.poisson.sf(np.floor(line), 3.0), N), line


def test_dispersion_matches_exact_negative_binomial():
    lam, k = 3.0, 4.0
    x = props.simulate(PropSpec(rate_per60=9.0, toi_mean=20.0, dispersion=k), N, seed=2)
    nb = stats.nbinom(k, k / (k + lam))
    for line in (1.5, 2.5, 4.5):
        assert within(props.prob_over(x, line)[0], nb.sf(np.floor(line)), N), line


def test_integer_line_has_a_push_and_probabilities_sum_to_one():
    x = props.simulate(PropSpec(9.0, 20.0), 500_000, seed=3)
    over, push, under = props.prob_over(x, 3)
    assert push == pytest.approx(stats.poisson.pmf(3, 3.0), abs=0.005)
    assert over + push + under == pytest.approx(1.0)


def test_rust_agrees_with_numpy_reference_with_all_features_on():
    spec = PropSpec(rate_per60=10.0, toi_mean=18.0, toi_sd=2.5, dispersion=6.0)
    a, b = props.simulate(spec, N, 7, game_sd=0.15), props.reference_counts(spec, N, 8, game_sd=0.15)
    assert abs(a.mean() - b.mean()) < 0.01
    assert abs(a.var() / b.var() - 1) < 0.01
    for line in (1.5, 2.5, 3.5, 4.5):
        assert abs(props.prob_over(a, line)[0] - props.prob_over(b, line)[0]) < 0.003, line


def test_seeded_and_independent_of_thread_count():
    spec = PropSpec(8.0, 18.0, 2.0, 5.0)
    a, b, c = props.simulate(spec, 100_003, 11, 0.1, threads=1), props.simulate(spec, 100_003, 11, 0.1, threads=8), props.simulate(spec, 100_003, 12, 0.1)
    assert np.array_equal(a, b)
    assert not np.array_equal(a, c)


def analytic_corr(l1, l2, shared_logvar, v1, v2):
    """Correlation of two Poisson counts whose means share mean-one lognormal factors.
    shared_logvar: log-variance of the factors they share; v1, v2: each one's total log-variance."""
    cov = l1 * l2 * np.expm1(shared_logvar)
    return cov / np.sqrt((l1 + l1**2 * np.expm1(v1)) * (l2 + l2**2 * np.expm1(v2)))


def test_game_simulation_matches_analytic_correlations():
    gs, ts = 0.2, 0.2
    # A and B: same team, 10 shots/60. C: opponent. D: same team as A, a low-rate player (e.g. points).
    specs = [PropSpec(10.0, 20.0, team=0), PropSpec(10.0, 20.0, team=0), PropSpec(10.0, 20.0, team=1), PropSpec(1.2, 20.0, team=0)]
    indep = props.simulate_game(specs, 600_000, 5)
    shared = props.simulate_game(specs, 600_000, 5, game_sd=gs, team_sd=ts)
    assert indep.shape == (600_000, 4) and indep.dtype == np.uint32
    assert np.abs(np.corrcoef(indep.T)[np.triu_indices(4, 1)]).max() < 0.01
    c = np.corrcoef(shared.T)
    total = gs**2 + ts**2
    lam, lam_low = 10 / 3, 0.4
    assert c[0, 1] == pytest.approx(analytic_corr(lam, lam, total, total, total), abs=0.01)   # same team, ~0.217
    assert c[0, 2] == pytest.approx(analytic_corr(lam, lam, gs**2, total, total), abs=0.01)   # opponents,  ~0.106
    assert c[0, 3] == pytest.approx(analytic_corr(lam, lam_low, total, total, total), abs=0.01)  # shots vs points, ~0.084
    # mean-one factors leave the marginals alone
    assert np.allclose(indep.mean(0), shared.mean(0), rtol=0.02)


def test_summary_reports_monte_carlo_error():
    s = props.summary(props.simulate(PropSpec(9.0, 20.0), 1_000_000, 4), [2.5, 3.5])
    assert s["n"] == 1_000_000 and s["mean"] == pytest.approx(3.0, abs=0.01)
    assert 0 < s["lines"][2.5]["se"] < 0.001
    assert s["quantiles"][0.5] == 3.0


@pytest.mark.parametrize("bad", [dict(rate_per60=-1.0, toi_mean=20.0), dict(rate_per60=5.0, toi_mean=0.0),
                                 dict(rate_per60=5.0, toi_mean=20.0, dispersion=0.0), dict(rate_per60=5.0, toi_mean=40.0)])
def test_invalid_inputs_raise_value_error(bad):
    with pytest.raises(ValueError):
        props.simulate(PropSpec(**bad), 10, 1)

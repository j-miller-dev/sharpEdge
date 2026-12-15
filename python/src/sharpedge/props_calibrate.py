"""Calibrate the prop simulator's variance parameters from per-game player logs.

Pipeline
  1. `expected_counts`: a walk-forward rate estimator. The prediction for a game uses only games on EARLIER DATES.
  2. `moment_estimates`: from residuals (count - prediction) recover, by the method of moments,
        c      excess squared CV of the count (the marginal over-dispersion)
        s_team covariance of teammates' residuals relative to the product of their expectations
        s_opp  the same for opponents
     and turn them into the engine's parameters:
        e^(game_sd^2) - 1                = s_opp
        e^(game_sd^2 + team_sd^2) - 1    = s_team
        (1 + toi_cv^2)(1 + 1/k) e^(game_sd^2 + team_sd^2) = 1 + c        (k = dispersion, inf if the right side is <= 1)
  3. `evaluate`: score the calibrated engine out of sample against a plain Poisson.

Calibration is for THIS rate estimator: estimation noise in the rate is absorbed into the dispersion.
The engine cannot represent negative shared effects (score effects make teams' shots trade off), so a
negative estimate is clamped to zero and reported.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import polars as pl

STAT_SQL = {"shots": "shots", "goals": "goals", "assists": "assists", "points": "points"}

LOG_SQL = """
SELECT p.game_id, g.starts_at::date AS date, g.season, p.player_id, p.team_id, (p.team_id = g.home_team_id) AS is_home,
       CASE WHEN p.position = 'D' THEN 'D' ELSE 'F' END AS pos, p.toi_seconds / 60.0 AS toi, p.shots, p.goals, p.assists, p.points
FROM player_game_stats p JOIN games g ON g.id = p.game_id
WHERE g.game_type = 2 AND p.toi_seconds > 0
ORDER BY g.starts_at, p.game_id, p.player_id
"""


def load_logs(conn) -> pl.DataFrame:
    cur = conn.execute(LOG_SQL)
    df = pl.DataFrame(cur.fetchall(), schema=[c.name for c in cur.description], orient="row")
    return df.with_columns(pl.col("date").cast(pl.Date))


def expected_counts(df: pl.DataFrame, stat: str, half_life_games: float = 25.0, prior_minutes: float = 300.0,
                    min_games: int = 10) -> pl.DataFrame:
    """Add `lam` (expected count) and `toi_hat` (expected minutes), using only games on strictly earlier dates.
    Per player: exponentially weighted rate per minute shrunk toward the F/D league rate seen so far."""
    df = df.sort("date", "game_id", "player_id")
    decay = 0.5 ** (1.0 / half_life_games)
    dates = df["date"].to_numpy().astype("datetime64[D]").astype(int)
    pid, pos = df["player_id"].to_numpy(), df["pos"].to_numpy()
    x, toi = df[STAT_SQL[stat]].to_numpy().astype(float), df["toi"].to_numpy().astype(float)
    n = len(df)
    lam, toi_hat, n_prior = np.full(n, np.nan), np.full(n, np.nan), np.zeros(n, int)

    state: dict[int, list] = {}                 # player -> [weighted events, weighted minutes, weighted games, weights sum, games seen]
    league = {"F": [0.0, 0.0], "D": [0.0, 0.0]}  # events, minutes seen so far (earlier dates only)
    i = 0
    while i < n:
        j = i
        while j < n and dates[j] == dates[i]:
            j += 1
        for r in range(i, j):                    # predict first ...
            s = state.get(pid[r])
            ev, mn = league[pos[r]]
            r0 = ev / mn if mn > 0 else np.nan
            if s is not None and s[4] >= min_games and r0 == r0:
                rate = (s[0] + prior_minutes * r0) / (s[1] + prior_minutes)
                toi_hat[r] = s[2] / s[3]
                lam[r] = rate * toi_hat[r]
                n_prior[r] = s[4]
        for r in range(i, j):                    # ... then learn from the day's games
            s = state.setdefault(pid[r], [0.0, 0.0, 0.0, 0.0, 0])
            s[0], s[1] = s[0] * decay + x[r], s[1] * decay + toi[r]
            s[2], s[3] = s[2] * decay + toi[r], s[3] * decay + 1.0
            s[4] += 1
            league[pos[r]][0] += x[r]
            league[pos[r]][1] += toi[r]
        i = j
    # NaN -> null, otherwise drop_nulls keeps them (polars treats NaN as an ordinary, largest value).
    return df.with_columns(pl.Series("lam", lam).fill_nan(None), pl.Series("toi_hat", toi_hat).fill_nan(None), pl.Series("n_prior", n_prior))


@dataclass
class Estimates:
    c: float                 # marginal excess squared CV
    s_team: float
    s_opp: float
    toi_cv: float            # relative sd of minutes played
    game_sd: float
    team_sd: float
    dispersion: float        # Gamma shape k (inf = Poisson)
    n_rows: int
    n_games: int
    notes: list = field(default_factory=list)

    def as_params(self) -> dict:
        return {"toi_cv": self.toi_cv, "dispersion": self.dispersion, "game_sd": self.game_sd, "team_sd": self.team_sd}


def _per_game_sums(game_id, team_id, is_home, lam, x, toi, toi_hat):
    """Per-game sufficient statistics so the bootstrap can resample games cheaply."""
    r = x - lam
    games, inv = np.unique(game_id, return_inverse=True)
    G = len(games)
    side = is_home.astype(int)                    # 1 = home, 0 = away
    k = inv * 2 + side
    sr = np.bincount(k, r, 2 * G).reshape(G, 2)
    sr2 = np.bincount(k, r * r, 2 * G).reshape(G, 2)
    sl = np.bincount(k, lam, 2 * G).reshape(G, 2)
    sl2 = np.bincount(k, lam * lam, 2 * G).reshape(G, 2)
    marg_num = np.bincount(inv, r * r - lam, G)    # sum of (r^2 - lam)
    marg_den = np.bincount(inv, lam * lam, G)      # sum of lam^2
    tz = (toi - toi_hat) / toi_hat
    toi_num = np.bincount(inv, tz * tz, G)
    cnt = np.bincount(inv, minlength=G).astype(float)
    team_num = ((sr**2 - sr2) / 2).sum(1)          # sum over same-team pairs of r_i r_j
    team_den = ((sl**2 - sl2) / 2).sum(1)
    opp_num = sr[:, 0] * sr[:, 1]
    opp_den = sl[:, 0] * sl[:, 1]
    return np.column_stack([marg_num, marg_den, team_num, team_den, opp_num, opp_den, toi_num, cnt])


def _from_sums(t: np.ndarray, notes: list | None = None) -> tuple:
    marg_num, marg_den, team_num, team_den, opp_num, opp_den, toi_num, cnt = t.sum(0)
    if not (marg_den > 0 and team_den > 0 and opp_den > 0 and cnt > 0):
        raise ValueError("not enough rated player-games in the training window to estimate variance parameters "
                         "(players need min_games prior games before they are rated)")
    c = marg_num / marg_den
    s_team, s_opp = team_num / team_den, opp_num / opp_den
    toi_cv = float(np.sqrt(toi_num / cnt))
    s_opp_c, s_team_c = max(s_opp, 0.0), max(s_team, 0.0)
    g2 = np.log1p(s_opp_c)
    t2 = max(np.log1p(s_team_c) - g2, 0.0)
    total = g2 + t2
    rhs = (1 + max(c, 0.0)) / ((1 + toi_cv**2) * np.exp(total))
    k = 1.0 / (rhs - 1.0) if rhs > 1.0 + 1e-9 else float("inf")
    if notes is not None:
        if s_opp < 0:
            notes.append(f"opponent covariance is negative ({s_opp:.4f}): score effects dominate pace; game_sd clamped to 0")
        if s_team < 0:
            notes.append(f"teammate covariance is negative ({s_team:.4f}): team_sd clamped to 0")
        if c <= 0:
            notes.append("no over-dispersion beyond Poisson")
    return c, s_team, s_opp, toi_cv, float(np.sqrt(g2)), float(np.sqrt(t2)), k


def moment_estimates(game_id, team_id, is_home, lam, x, toi, toi_hat, bootstrap: int = 0, seed: int = 0):
    """Estimate the engine's variance parameters. With bootstrap > 0 also returns 5-95% intervals (resampling games)."""
    game_id, team_id, is_home = map(np.asarray, (game_id, team_id, is_home))
    lam, x, toi, toi_hat = (np.asarray(a, float) for a in (lam, x, toi, toi_hat))
    sums = _per_game_sums(game_id, team_id, is_home, lam, x, toi, toi_hat)
    notes: list = []
    c, s_team, s_opp, toi_cv, g, t, k = _from_sums(sums, notes)
    est = Estimates(c, s_team, s_opp, toi_cv, g, t, k, len(x), len(sums), notes)
    if not bootstrap:
        return est
    rng = np.random.default_rng(seed)
    reps = [np.array(_from_sums(sums[rng.integers(0, len(sums), len(sums))])) for _ in range(bootstrap)]
    reps = np.array(reps)
    names = ["c", "s_team", "s_opp", "toi_cv", "game_sd", "team_sd", "dispersion"]
    lo, hi = np.nanpercentile(np.where(np.isfinite(reps), reps, 1e9), [5, 95], axis=0)
    return est, {n: (float(a), float(b)) for n, a, b in zip(names, lo, hi)}


# ---------------------------------------------------------------------------------------------------------------
# Out-of-sample evaluation
# ---------------------------------------------------------------------------------------------------------------
LINES = {"shots": [0.5, 1.5, 2.5, 3.5, 4.5], "goals": [0.5, 1.5], "assists": [0.5, 1.5], "points": [0.5, 1.5]}
PLACEHOLDER = {"toi_sd_min": 2.0, "dispersion": float("inf"), "game_sd": 0.0}   # what `sharpedge props` used before calibration


def _pmf_matrix(lam_bin, toi_hat_bin, toi_cv, dispersion, env_sd, max_x, n_sims, seed):
    """Predictive pmf over 0..max_x for one bin, simulated by the Rust engine (marginal env = game + team factors)."""
    spec = PropSpec(rate_per60=lam_bin / toi_hat_bin * 60, toi_mean=toi_hat_bin, toi_sd=toi_cv * toi_hat_bin, dispersion=dispersion,
                    toi_min=0.5, toi_max=45.0)
    x = props.simulate(spec, n_sims, seed, game_sd=env_sd)
    return np.bincount(np.minimum(x, max_x), minlength=max_x + 1) / n_sims


def evaluate(x, lam, toi_hat, params: dict, stat: str, bins: int = 20, n_sims: int = 400_000, seed: int = 1) -> dict:
    """Score predictive count distributions on data the parameters were NOT fitted on.
    Compares: calibrated engine, the old placeholder settings, and plain Poisson(lam)."""
    from scipy import stats as st

    x, lam, toi_hat = (np.asarray(a, float) for a in (x, lam, toi_hat))
    xi = x.astype(int)
    max_x = int(max(xi.max(), 12))
    edges = np.quantile(lam, np.linspace(0, 1, bins + 1))
    which = np.clip(np.searchsorted(edges, lam, side="right") - 1, 0, bins - 1)
    env = float(np.sqrt(params["game_sd"] ** 2 + params["team_sd"] ** 2))
    models = {
        "calibrated": lambda l, t: _pmf_matrix(l, t, params["toi_cv"], params["dispersion"], env, max_x, n_sims, seed),
        "placeholder": lambda l, t: _pmf_matrix(l, t, PLACEHOLDER["toi_sd_min"] / t, PLACEHOLDER["dispersion"], 0.0, max_x, n_sims, seed),
        "poisson": lambda l, t: st.poisson.pmf(np.arange(max_x + 1), l),
    }
    lines = LINES[stat]
    pred = {m: {"logscore": np.zeros(len(x)), "over": np.zeros((len(x), len(lines)))} for m in models}
    for b in range(bins):
        idx = np.where(which == b)[0]
        if not len(idx):
            continue
        l, t = float(lam[idx].mean()), float(toi_hat[idx].mean())
        for m, fn in models.items():
            pmf = np.clip(fn(l, t), 1e-6, None)
            pmf = pmf / pmf.sum()
            pred[m]["logscore"][idx] = np.log(pmf[np.minimum(xi[idx], max_x)])
            for j, line in enumerate(lines):
                pred[m]["over"][idx, j] = pmf[np.arange(max_x + 1) > line].sum()
    out = {"n": len(x), "mean_ratio": float(x.mean() / lam.mean()), "models": {}, "lines": {}}
    for m in models:
        out["models"][m] = {"mean_logscore": float(pred[m]["logscore"].mean())}
    for j, line in enumerate(lines):
        y = (x > line).astype(float)
        row = {"observed_rate": float(y.mean())}
        for m in models:
            p = np.clip(pred[m]["over"][:, j], 1e-9, 1 - 1e-9)
            row[m] = {"brier": float(np.mean((p - y) ** 2)), "log_loss": float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p))),
                      "mean_p": float(p.mean())}
        out["lines"][line] = row
    return out


from . import props  # noqa: E402  (placed last: props builds the Rust module, which analysis-only imports above do not need)
from .props import PropSpec  # noqa: E402

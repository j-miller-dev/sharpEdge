"""Poisson goals model: attack and defence strength per team, home ice, exponential recency weighting.

log(lambda_home) = mu + home + att[home_team] - def[away_team]
log(lambda_away) = mu        + att[away_team] - def[home_team]

Fitted on regulation goals. Tied regulation games go to extra time; the extra-time winner is modelled
as a coin with the home side's historical share of extra-time wins.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import minimize
from scipy.stats import poisson

MAX_GOALS = 15


@dataclass
class Params:
    half_life_days: float | None = 730.0   # None = no recency weighting
    ridge: float = 20.0                    # shrinks attack/defence toward the league average


@dataclass
class PoissonModel:
    params: Params = field(default_factory=Params)
    mu: float = 0.0
    home: float = 0.0
    att: dict = field(default_factory=dict)
    dfn: dict = field(default_factory=dict)
    p_home_extra: float = 0.5

    def fit(self, home_ids, away_ids, home_goals, away_goals, ages_days, home_won_extra=None):
        """All arguments are equal-length arrays. ages_days = days between each game and the prediction date.
        home_won_extra: boolean array, True/False for games decided after regulation, NaN/None elsewhere."""
        teams = sorted(set(home_ids) | set(away_ids))
        idx = {t: i for i, t in enumerate(teams)}
        T = len(teams)
        hi = np.array([idx[t] for t in home_ids])
        ai = np.array([idx[t] for t in away_ids])
        hg = np.asarray(home_goals, float)
        ag = np.asarray(away_goals, float)
        hl = self.params.half_life_days
        w = np.ones(len(hg)) if hl is None else 0.5 ** (np.asarray(ages_days, float) / hl)
        ridge = self.params.ridge

        def nll(theta):
            mu, h, att, dfn = theta[0], theta[1], theta[2:2 + T], theta[2 + T:]
            lh = np.exp(mu + h + att[hi] - dfn[ai])
            la = np.exp(mu + att[ai] - dfn[hi])
            loss = np.sum(w * (lh - hg * np.log(lh) + la - ag * np.log(la))) + 0.5 * ridge * (att @ att + dfn @ dfn)
            rh, ra = w * (lh - hg), w * (la - ag)
            g = np.empty_like(theta)
            g[0] = rh.sum() + ra.sum()
            g[1] = rh.sum()
            g[2:2 + T] = np.bincount(hi, rh, T) + np.bincount(ai, ra, T) + ridge * att
            g[2 + T:] = -np.bincount(ai, rh, T) - np.bincount(hi, ra, T) + ridge * dfn
            return loss, g

        theta0 = np.zeros(2 + 2 * T)
        theta0[0] = np.log(max((hg.mean() + ag.mean()) / 2, 0.1))
        res = minimize(nll, theta0, jac=True, method="L-BFGS-B")
        self.mu, self.home = float(res.x[0]), float(res.x[1])
        self.att = {t: float(res.x[2 + i]) for t, i in idx.items()}
        self.dfn = {t: float(res.x[2 + T + i]) for t, i in idx.items()}

        if home_won_extra is not None:
            m = ~np.isnan(np.asarray(home_won_extra, float))
            if m.any():
                ww, he = w[m], np.asarray(home_won_extra, float)[m]
                self.p_home_extra = float((ww * he).sum() / ww.sum())
        return self

    def expected_goals(self, home_id, away_id) -> tuple[float, float]:
        """Unseen teams (expansion, relocation) get average strength (0)."""
        a_h, d_h = self.att.get(home_id, 0.0), self.dfn.get(home_id, 0.0)
        a_a, d_a = self.att.get(away_id, 0.0), self.dfn.get(away_id, 0.0)
        return float(np.exp(self.mu + self.home + a_h - d_a)), float(np.exp(self.mu + a_a - d_h))

    def outcome_probs(self, home_id, away_id) -> dict:
        """P(home wins in regulation), P(regulation tie), P(away wins in regulation) and P(home wins the game)."""
        return self.probs_from_lambdas(*self.expected_goals(home_id, away_id))

    def probs_from_lambdas(self, lh: float, la: float) -> dict:
        k = np.arange(MAX_GOALS + 1)
        grid = np.outer(poisson.pmf(k, lh), poisson.pmf(k, la))
        grid /= grid.sum()
        p_home_reg, p_away_reg = np.tril(grid, -1).sum(), np.triu(grid, 1).sum()
        p_tie = np.trace(grid)
        return {"home_reg": float(p_home_reg), "tie": float(p_tie), "away_reg": float(p_away_reg),
                "home_win": float(p_home_reg + p_tie * self.p_home_extra)}

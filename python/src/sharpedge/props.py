"""Player prop simulation. The heavy lifting is the Rust engine (`sim/`, module `sharpedge_sim`).

Build it once:  cd sim && maturin develop --release
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

try:
    import sharpedge_sim as _sim
except ImportError as e:  # pragma: no cover
    raise ImportError("sharpedge_sim is not built. Run: cd sim && maturin develop --release") from e


@dataclass(frozen=True)
class PropSpec:
    """One player's count process for one game (shots on goal, goals, assists, points...).

    rate_per60: expected events per 60 minutes. toi_mean/toi_sd: minutes. dispersion: Gamma shape k (inf = Poisson).
    team: 0/1 index, players with the same index share a team factor in `simulate_game`.
    """
    rate_per60: float
    toi_mean: float
    toi_sd: float = 0.0
    dispersion: float = float("inf")
    team: int = 0
    toi_min: float = 4.0
    toi_max: float = 35.0


def simulate(spec: PropSpec, n: int, seed: int, game_sd: float = 0.0, threads: int | None = None) -> np.ndarray:
    """n simulated counts for one player. Same seed -> identical array, whatever `threads` is."""
    return _sim.simulate_counts(spec.rate_per60, spec.toi_mean, spec.toi_sd, spec.dispersion, game_sd, n, seed,
                                spec.toi_min, spec.toi_max, threads)


def simulate_game(specs: list[PropSpec], n: int, seed: int, game_sd: float = 0.0, team_sd: float = 0.0,
                  threads: int | None = None) -> np.ndarray:
    """n x len(specs) matrix. Players share the game and team factors, so combinations are correlated."""
    f = lambda attr, dt=float: np.array([getattr(s, attr) for s in specs], dtype=dt)  # noqa: E731
    return _sim.simulate_game(f("rate_per60"), f("toi_mean"), f("toi_sd"), f("dispersion"), f("team", np.int64),
                              game_sd, team_sd, n, seed, f("toi_min"), f("toi_max"), threads)


def prob_over(samples: np.ndarray, line: float) -> tuple[float, float, float]:
    """(P(over), P(push), P(under)) for a line. 2.5 can't push; an integer line 3 pushes on exactly 3."""
    x = np.asarray(samples)
    return float((x > line).mean()), float((x == line).mean()), float((x < line).mean())


def summary(samples: np.ndarray, lines: list[float]) -> dict:
    """Mean, sd, quantiles and, per line, the over/push/under probabilities with their Monte Carlo standard error."""
    x = np.asarray(samples)
    n = len(x)
    out = {"n": n, "mean": float(x.mean()), "sd": float(x.std(ddof=1)),
           "quantiles": {q: float(np.quantile(x, q)) for q in (0.05, 0.25, 0.5, 0.75, 0.95)}, "lines": {}}
    for line in lines:
        o, p, u = prob_over(x, line)
        out["lines"][line] = {"over": o, "push": p, "under": u, "se": float(np.sqrt(o * (1 - o) / n))}
    return out


def reference_counts(spec: PropSpec, n: int, seed: int, game_sd: float = 0.0) -> np.ndarray:
    """Plain numpy implementation of the same model. Slower, different RNG: used to cross-check the Rust engine."""
    rng = np.random.default_rng(seed)
    toi = np.full(n, spec.toi_mean)
    if spec.toi_sd > 0:
        toi = rng.normal(spec.toi_mean, spec.toi_sd, n)
        for _ in range(16):
            bad = (toi < spec.toi_min) | (toi > spec.toi_max)
            if not bad.any():
                break
            toi[bad] = rng.normal(spec.toi_mean, spec.toi_sd, bad.sum())
        toi = np.clip(toi, spec.toi_min, spec.toi_max)
    skill = rng.gamma(spec.dispersion, 1 / spec.dispersion, n) if np.isfinite(spec.dispersion) else np.ones(n)
    env = np.exp(game_sd * rng.standard_normal(n) - 0.5 * game_sd**2) if game_sd > 0 else np.ones(n)
    return rng.poisson(spec.rate_per60 / 60 * toi * skill * env).astype(np.uint32)


STATS = {  # prop name -> SQL expression over mp_skater_seasons (situation 'all')
    "shots": "shots_on_goal", "goals": "goals", "assists": "primary_assists + secondary_assists", "points": "points",
}


def season_rate(conn, player: str, season: int, stat: str) -> dict:
    """Per-60 rate and average TOI for a player's season from MoneyPuck (all teams if traded).
    `player` is a numeric NHL id or a name fragment; it must match exactly one player."""
    expr = STATS[stat]
    where, arg = ("player_id = %s", int(player)) if str(player).isdigit() else ("name ILIKE %s", f"%{player}%")
    rows = conn.execute(
        f"""SELECT player_id, max(name), sum({expr}), sum(ice_time), sum(games_played)
            FROM mp_skater_seasons WHERE situation = 'all' AND season = %s AND {where} GROUP BY player_id""", (season, arg)).fetchall()
    if len(rows) != 1:
        raise LookupError(f"{player!r} matched {len(rows)} players in {season}: {[r[1] for r in rows][:5]}")
    pid, name, events, secs, gp = rows[0]
    return {"player_id": pid, "name": name, "games": int(gp), "events": float(events), "rate_per60": float(events) / float(secs) * 3600,
            "toi_mean": float(secs) / int(gp) / 60}

"""Tune, validate and (once) hold out the Poisson baseline. Split by time only.

Seasons are NHL start years (2024 = 2024-25). Season s runs 1 Sep s to 31 Aug s+1.
  tune      2022, 2023  hyper-parameter search
  validate  2024        one look at the chosen parameters
  holdout   2025        untouched until --final; evaluated once
  live      2026        the current season, forward-only
"""
from __future__ import annotations

import datetime as dt
import itertools
import json
import subprocess

import polars as pl
import psycopg

from .backtest import Result, XgBlend, walk_forward
from .models.poisson import Params

SPLITS = {"tune": (2022, 2023), "validate": (2024, 2024), "holdout": (2025, 2025), "live": (2026, 2026)}
GRID = {"half_life_days": [60.0, 90.0, 120.0, 180.0, 365.0, 730.0, 1460.0, None], "ridge": [5.0, 20.0, 60.0]}


def window(split: str) -> tuple[dt.date, dt.date]:
    a, b = SPLITS[split]
    return dt.date(a, 9, 1), dt.date(b + 1, 8, 31)


def git_sha() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    except Exception:
        return None


def tune(games: pl.DataFrame) -> list[tuple[Params, Result]]:
    start, end = window("tune")
    out = []
    for hl, ridge in itertools.product(GRID["half_life_days"], GRID["ridge"]):
        p = Params(hl, ridge)
        out.append((p, walk_forward(games, start, end, p)))
    return sorted(out, key=lambda x: x[1].log_loss)


def save(conn: psycopg.Connection, name: str, params: Params, split: str, r: Result, trained_through: dt.date) -> int:
    start, end = window(split)
    row = conn.execute(
        "INSERT INTO model_versions (name, git_sha, params, trained_through) VALUES (%s,%s,%s,%s) RETURNING id",
        (name, git_sha(), json.dumps({"half_life_days": params.half_life_days, "ridge": params.ridge, "refit_days": 7}), trained_through),
    ).fetchone()
    conn.execute(
        """INSERT INTO evaluations (model_version_id, split, window_start, window_end, n_games, brier, log_loss,
           baseline_brier, baseline_log_loss, calibration) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (row[0], split, start, end, r.preds.height, r.brier, r.log_loss, r.baseline_brier, r.baseline_log_loss, json.dumps(r.calibration)),
    )
    return row[0]


XG_GRID = {"weight": [0.25, 0.5, 0.75, 1.0], "kind": ["raw", "adj"], "half_life_days": [180.0, 365.0]}


def tune_xg(games: pl.DataFrame, params: Params) -> list[tuple[XgBlend, Result]]:
    """Choose the xG blend on the tune seasons only, holding the goals model fixed."""
    start, end = window("tune")
    out = []
    for w, kind, hl in itertools.product(XG_GRID["weight"], XG_GRID["kind"], XG_GRID["half_life_days"]):
        b = XgBlend(w, kind, hl)
        out.append((b, walk_forward(games, start, end, params, xg=b)))
    return sorted(out, key=lambda x: x[1].log_loss)


def paired_difference(a: Result, b: Result, n_boot: int = 2000, seed: int = 0) -> dict:
    """Mean per-game log-loss difference (a minus b; negative = a better) with a game-level bootstrap 95% interval."""
    import numpy as np
    j = a.preds.join(b.preds, on="game_id", suffix="_b")
    y = j["y"].to_numpy()
    pa, pb = j["p"].to_numpy(), j["p_b"].to_numpy()
    la = -(y * np.log(pa) + (1 - y) * np.log(1 - pa))
    lb = -(y * np.log(pb) + (1 - y) * np.log(1 - pb))
    d = la - lb
    rng = np.random.default_rng(seed)
    boots = [d[rng.integers(0, len(d), len(d))].mean() for _ in range(n_boot)]
    return {"n": len(d), "mean": float(d.mean()), "lo": float(np.percentile(boots, 2.5)), "hi": float(np.percentile(boots, 97.5))}

//! PyO3 bindings for the prop simulation core.
mod core;

use numpy::{IntoPyArray, PyArray1, PyArray2, PyArrayMethods, PyReadonlyArray1};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

use crate::core::{GameFactors, Player};

/// Simulate `n` games for ONE player. Returns a uint32 array of counts (shots, goals, assists, ...).
///
/// rate_per60: expected events per 60 minutes. toi_mean/toi_sd: minutes played (truncated to [toi_min, toi_max]).
/// dispersion: Gamma shape k for player-game variation (inf = Poisson). game_sd: log-sd of the game-pace factor.
/// The same `seed` always returns the same array, whatever `threads` is.
#[pyfunction]
#[pyo3(signature = (rate_per60, toi_mean, toi_sd, dispersion, game_sd, n, seed, toi_min=4.0, toi_max=35.0, threads=None))]
#[allow(clippy::too_many_arguments)]
fn simulate_counts<'py>(
    py: Python<'py>, rate_per60: f64, toi_mean: f64, toi_sd: f64, dispersion: f64, game_sd: f64, n: usize, seed: u64,
    toi_min: f64, toi_max: f64, threads: Option<usize>,
) -> PyResult<Bound<'py, PyArray1<u32>>> {
    let player = Player { rate_per60, toi_mean, toi_sd, toi_min, toi_max, dispersion, team: 0 };
    let factors = GameFactors { game_sd, team_sd: 0.0 };
    core::validate(std::slice::from_ref(&player), &factors).map_err(PyValueError::new_err)?;
    let out = py.detach(|| core::simulate_counts(&player, game_sd, n, seed, threads));
    Ok(out.into_pyarray(py))
}

/// Simulate `n` games for several players TOGETHER, so their counts share the game and team factors.
/// All per-player arguments are equal-length 1-D arrays; `team` holds 0, 1, ... team indices.
/// Returns an `n x players` uint32 matrix. Use it for same-game combinations (e.g. a player's shots and points).
#[pyfunction]
#[pyo3(signature = (rate_per60, toi_mean, toi_sd, dispersion, team, game_sd, team_sd, n, seed, toi_min=None, toi_max=None, threads=None))]
#[allow(clippy::too_many_arguments)]
fn simulate_game<'py>(
    py: Python<'py>, rate_per60: PyReadonlyArray1<'py, f64>, toi_mean: PyReadonlyArray1<'py, f64>, toi_sd: PyReadonlyArray1<'py, f64>,
    dispersion: PyReadonlyArray1<'py, f64>, team: PyReadonlyArray1<'py, i64>, game_sd: f64, team_sd: f64, n: usize, seed: u64,
    toi_min: Option<PyReadonlyArray1<'py, f64>>, toi_max: Option<PyReadonlyArray1<'py, f64>>, threads: Option<usize>,
) -> PyResult<Bound<'py, PyArray2<u32>>> {
    let (r, m, s, d, t) = (rate_per60.as_slice()?, toi_mean.as_slice()?, toi_sd.as_slice()?, dispersion.as_slice()?, team.as_slice()?);
    let len = r.len();
    if [m.len(), s.len(), d.len(), t.len()].iter().any(|&l| l != len) {
        return Err(PyValueError::new_err("per-player arrays must all have the same length"));
    }
    let lo = toi_min.as_ref().map(|a| a.as_slice()).transpose()?;
    let hi = toi_max.as_ref().map(|a| a.as_slice()).transpose()?;
    if lo.is_some_and(|a| a.len() != len) || hi.is_some_and(|a| a.len() != len) {
        return Err(PyValueError::new_err("toi_min/toi_max must match the number of players"));
    }
    if t.iter().any(|&x| x < 0) {
        return Err(PyValueError::new_err("team indices must be >= 0"));
    }
    let players: Vec<Player> = (0..len)
        .map(|i| Player {
            rate_per60: r[i], toi_mean: m[i], toi_sd: s[i], dispersion: d[i], team: t[i] as usize,
            toi_min: lo.map_or(4.0, |a| a[i]), toi_max: hi.map_or(35.0, |a| a[i]),
        })
        .collect();
    let factors = GameFactors { game_sd, team_sd };
    core::validate(&players, &factors).map_err(PyValueError::new_err)?;
    let flat = py.detach(|| core::simulate_game(&players, &factors, n, seed, threads));
    Ok(flat.into_pyarray(py).reshape([n, len])?)
}

#[pymodule]
fn sharpedge_sim(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(simulate_counts, m)?)?;
    m.add_function(wrap_pyfunction!(simulate_game, m)?)?;
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    Ok(())
}

//! Player-prop Monte Carlo core. No Python in here, so it is unit-testable with plain `cargo test`.
//!
//! Model for one player in one game (counts: shots on goal, goals, assists, points):
//!   toi      ~ Normal(toi_mean, toi_sd) truncated to [toi_min, toi_max]      minutes played
//!   skill    ~ Gamma(k, 1/k)                       mean 1; k = dispersion (infinity = no extra variance)
//!   env      ~ LogNormal(-s^2/2, s)                mean 1; shared by everyone in the game (pace)
//!   team_env ~ LogNormal(-s^2/2, s)                mean 1; shared by one team (power plays, score effects)
//!   count    ~ Poisson(rate_per60 / 60 * toi * skill * env * team_env)
//!
//! With toi_sd = 0 and no shared factors this is exactly Negative Binomial(k, mean) (Poisson if k = inf).
//! The shared factors are what let several props in one game be simulated *together* with realistic correlation.
//!
//! Reproducibility: the output is split into fixed-size blocks, each block has its own ChaCha stream derived
//! from (seed, block index). Results are therefore identical for any number of threads.

use rand::SeedableRng;
use rand_chacha::ChaCha8Rng;
use rand_distr::{Distribution, Gamma, Normal, Poisson, StandardNormal};
use rayon::prelude::*;

pub const BLOCK: usize = 2048;

#[derive(Clone, Debug)]
pub struct Player {
    pub rate_per60: f64,
    pub toi_mean: f64,
    pub toi_sd: f64,
    pub toi_min: f64,
    pub toi_max: f64,
    /// Gamma shape k of the player-game skill factor. `f64::INFINITY` means Poisson (no extra variance).
    pub dispersion: f64,
    /// Index of the player's team for `team_sd`. Players with the same index share a team factor.
    pub team: usize,
}

#[derive(Clone, Debug)]
pub struct GameFactors {
    /// Log-sd of the factor shared by every player in the game.
    pub game_sd: f64,
    /// Log-sd of the factor shared within a team.
    pub team_sd: f64,
}

pub fn validate(players: &[Player], f: &GameFactors) -> Result<(), String> {
    if players.is_empty() {
        return Err("at least one player is required".into());
    }
    for (i, p) in players.iter().enumerate() {
        let bad = |x: f64| !x.is_finite() || x < 0.0;
        if bad(p.rate_per60) {
            return Err(format!("player {i}: rate_per60 must be finite and >= 0"));
        }
        if !(p.toi_mean.is_finite() && p.toi_mean > 0.0) || bad(p.toi_sd) {
            return Err(format!("player {i}: toi_mean must be > 0 and toi_sd >= 0"));
        }
        if !(p.toi_min >= 0.0 && p.toi_max > p.toi_min) || p.toi_mean < p.toi_min || p.toi_mean > p.toi_max {
            return Err(format!("player {i}: need 0 <= toi_min <= toi_mean <= toi_max, toi_max > toi_min"));
        }
        if p.dispersion.is_nan() || p.dispersion <= 0.0 {
            return Err(format!("player {i}: dispersion must be > 0 (use inf for Poisson)"));
        }
    }
    if !(f.game_sd.is_finite() && f.game_sd >= 0.0 && f.team_sd.is_finite() && f.team_sd >= 0.0) {
        return Err("game_sd and team_sd must be finite and >= 0".into());
    }
    Ok(())
}

/// Per-block RNG stream: a splitmix64 hash of (seed, block) so streams do not overlap or correlate.
fn block_rng(seed: u64, block: u64) -> ChaCha8Rng {
    let mut z = seed ^ block.wrapping_mul(0x9E37_79B9_7F4A_7C15);
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    ChaCha8Rng::seed_from_u64(z ^ (z >> 31))
}

fn lognormal_mean_one(rng: &mut ChaCha8Rng, sd: f64) -> f64 {
    if sd == 0.0 {
        return 1.0;
    }
    let z: f64 = StandardNormal.sample(rng);
    (sd * z - 0.5 * sd * sd).exp()
}

struct Prepared<'a> {
    p: &'a Player,
    toi: Option<Normal<f64>>,
    skill: Option<Gamma<f64>>,
}

fn prepare<'a>(players: &'a [Player]) -> Vec<Prepared<'a>> {
    players
        .iter()
        .map(|p| Prepared {
            p,
            toi: (p.toi_sd > 0.0).then(|| Normal::new(p.toi_mean, p.toi_sd).expect("validated")),
            skill: p.dispersion.is_finite().then(|| Gamma::new(p.dispersion, 1.0 / p.dispersion).expect("validated")),
        })
        .collect()
}

fn sample_toi(rng: &mut ChaCha8Rng, pp: &Prepared) -> f64 {
    let p = pp.p;
    let Some(n) = &pp.toi else { return p.toi_mean };
    // Rejection sampling into [toi_min, toi_max]; fall back to clamping in the (very unlikely) long tail.
    for _ in 0..16 {
        let t = n.sample(rng);
        if t >= p.toi_min && t <= p.toi_max {
            return t;
        }
    }
    n.sample(rng).clamp(p.toi_min, p.toi_max)
}

fn sample_count(rng: &mut ChaCha8Rng, pp: &Prepared, env: f64) -> u32 {
    let toi = sample_toi(rng, pp);
    let skill = pp.skill.as_ref().map_or(1.0, |g| g.sample(rng));
    let lambda = pp.p.rate_per60 / 60.0 * toi * skill * env;
    if lambda <= 0.0 {
        return 0;
    }
    Poisson::new(lambda).expect("lambda > 0").sample(rng) as u32
}

/// Simulate `n` games for `players`. Returns a row-major `n x players.len()` matrix of counts.
pub fn simulate_game(players: &[Player], factors: &GameFactors, n: usize, seed: u64, threads: Option<usize>) -> Vec<u32> {
    let prepared = prepare(players);
    let p = players.len();
    let n_teams = players.iter().map(|x| x.team).max().unwrap_or(0) + 1;
    let mut out = vec![0u32; n * p];

    let work = |out: &mut Vec<u32>| {
        out.par_chunks_mut(BLOCK * p).enumerate().for_each(|(b, chunk)| {
            let mut rng = block_rng(seed, b as u64);
            let mut team_env = vec![1.0; n_teams];
            for row in chunk.chunks_mut(p) {
                let game = lognormal_mean_one(&mut rng, factors.game_sd);
                for t in team_env.iter_mut() {
                    *t = lognormal_mean_one(&mut rng, factors.team_sd);
                }
                for (cell, pp) in row.iter_mut().zip(&prepared) {
                    *cell = sample_count(&mut rng, pp, game * team_env[pp.p.team]);
                }
            }
        });
    };

    match threads {
        Some(t) => rayon::ThreadPoolBuilder::new().num_threads(t.max(1)).build().expect("thread pool").install(|| work(&mut out)),
        None => work(&mut out),
    }
    out
}

/// Single player convenience wrapper: `n` simulated counts.
pub fn simulate_counts(player: &Player, game_sd: f64, n: usize, seed: u64, threads: Option<usize>) -> Vec<u32> {
    simulate_game(std::slice::from_ref(player), &GameFactors { game_sd, team_sd: 0.0 }, n, seed, threads)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn player(rate: f64, toi: f64, toi_sd: f64, k: f64) -> Player {
        Player { rate_per60: rate, toi_mean: toi, toi_sd, toi_min: 5.0, toi_max: 30.0, dispersion: k, team: 0 }
    }
    fn mean(x: &[u32]) -> f64 {
        x.iter().map(|&v| v as f64).sum::<f64>() / x.len() as f64
    }
    fn var(x: &[u32]) -> f64 {
        let m = mean(x);
        x.iter().map(|&v| (v as f64 - m).powi(2)).sum::<f64>() / (x.len() - 1) as f64
    }

    #[test]
    fn poisson_case_has_mean_equal_variance() {
        // 9 shots per 60 over 20 minutes = lambda 3
        let x = simulate_counts(&player(9.0, 20.0, 0.0, f64::INFINITY), 0.0, 400_000, 1, None);
        assert!((mean(&x) - 3.0).abs() < 0.02, "mean {}", mean(&x));
        assert!((var(&x) - 3.0).abs() < 0.06, "var {}", var(&x));
    }

    #[test]
    fn negative_binomial_variance_is_lambda_plus_lambda_squared_over_k() {
        let (lam, k) = (3.0, 4.0);
        let x = simulate_counts(&player(9.0, 20.0, 0.0, k), 0.0, 600_000, 2, None);
        assert!((mean(&x) - lam).abs() < 0.02);
        let expected = lam + lam * lam / k; // 5.25
        assert!((var(&x) - expected).abs() < 0.1, "var {} vs {}", var(&x), expected);
    }

    #[test]
    fn same_seed_gives_identical_output_for_any_thread_count() {
        let p = [player(10.0, 18.0, 2.5, 6.0), player(4.0, 15.0, 2.0, 3.0)];
        let f = GameFactors { game_sd: 0.1, team_sd: 0.15 };
        let a = simulate_game(&p, &f, 50_001, 42, Some(1));
        let b = simulate_game(&p, &f, 50_001, 42, Some(7));
        let c = simulate_game(&p, &f, 50_001, 43, Some(4));
        assert_eq!(a, b);
        assert_ne!(a, c);
    }

    #[test]
    fn shared_game_factor_correlates_players_and_zero_factor_does_not() {
        let mut p = [player(12.0, 20.0, 0.0, f64::INFINITY), player(12.0, 20.0, 0.0, f64::INFINITY)];
        p[1].team = 1;
        let corr = |f: GameFactors| {
            let x = simulate_game(&p, &f, 300_000, 5, None);
            let (a, b): (Vec<f64>, Vec<f64>) = x.chunks(2).map(|r| (r[0] as f64, r[1] as f64)).unzip();
            let (ma, mb) = (a.iter().sum::<f64>() / a.len() as f64, b.iter().sum::<f64>() / b.len() as f64);
            let cov: f64 = a.iter().zip(&b).map(|(x, y)| (x - ma) * (y - mb)).sum::<f64>() / a.len() as f64;
            let (va, vb) = (a.iter().map(|x| (x - ma).powi(2)).sum::<f64>() / a.len() as f64, b.iter().map(|y| (y - mb).powi(2)).sum::<f64>() / b.len() as f64);
            cov / (va * vb).sqrt()
        };
        assert!(corr(GameFactors { game_sd: 0.0, team_sd: 0.0 }).abs() < 0.01);
        assert!(corr(GameFactors { game_sd: 0.2, team_sd: 0.0 }) > 0.05);
    }

    #[test]
    fn toi_is_truncated_and_zero_rate_gives_zero() {
        let x = simulate_counts(&player(0.0, 18.0, 3.0, 2.0), 0.1, 10_000, 3, None);
        assert!(x.iter().all(|&v| v == 0));
        assert!(validate(&[player(1.0, 40.0, 1.0, 2.0)], &GameFactors { game_sd: 0.0, team_sd: 0.0 }).is_err()); // mean above toi_max
        assert!(validate(&[player(1.0, 20.0, 1.0, 0.0)], &GameFactors { game_sd: 0.0, team_sd: 0.0 }).is_err()); // dispersion 0
    }
}

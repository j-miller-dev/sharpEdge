"""Rust engine vs the plain numpy reference. Run: python benchmarks/bench_sim.py"""
import os
import time

import numpy as np

from sharpedge import props
from sharpedge.props import PropSpec

spec = PropSpec(rate_per60=10.0, toi_mean=18.0, toi_sd=2.5, dispersion=6.0)
print(f"cpus available: {os.cpu_count()}")


def best(fn, repeat=3):
    out = []
    for _ in range(repeat):
        t = time.perf_counter(); fn(); out.append(time.perf_counter() - t)
    return min(out)


for n in (100_000, 1_000_000, 10_000_000):
    t_np = best(lambda: props.reference_counts(spec, n, 1, 0.15))
    t_r1 = best(lambda: props.simulate(spec, n, 1, 0.15, threads=1))
    t_rn = best(lambda: props.simulate(spec, n, 1, 0.15))
    print(f"single player n={n:>10,}: numpy {t_np*1000:8.1f} ms | rust 1 thread {t_r1*1000:8.1f} ms ({t_np/t_r1:4.1f}x) | rust all threads {t_rn*1000:8.1f} ms ({t_np/t_rn:4.1f}x)")

# A whole game: 36 skaters (18 per team), 1M sims, correlated. numpy needs a loop over players.
specs = [PropSpec(rate_per60=r, toi_mean=t, toi_sd=2.0, dispersion=6.0, team=i % 2) for i, (r, t) in enumerate(zip(np.linspace(2, 12, 36), np.linspace(10, 22, 36)))]
n = 1_000_000
t_np = best(lambda: [props.reference_counts(s, n, i, 0.15) for i, s in enumerate(specs)], 2)
t_rn = best(lambda: props.simulate_game(specs, n, 1, 0.1, 0.1), 2)
print(f"whole game 36 players x {n:,} sims: numpy (independent, looped) {t_np:6.2f} s | rust (correlated) {t_rn:6.2f} s ({t_np/t_rn:4.1f}x)")

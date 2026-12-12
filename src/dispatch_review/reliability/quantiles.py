"""Median and p90 from the pickup-cohort histogram. These are APPROXIMATIONS (linear
interpolation inside a bin); `run.histogram_error` measures their error on the trip samples.
Percentiles are always recomputed from summed histograms, never averaged."""
from __future__ import annotations

import numpy as np

EDGES_MIN = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20,
             25, 30, 35, 40, 45, 50, 55, 60, 90, 120]   # last bin is [120, inf)


def from_histogram(counts, q: float) -> float:
    counts = np.asarray(counts, dtype=float)
    tot = counts.sum()
    if tot == 0:
        return float("nan")
    cum = np.cumsum(counts)
    i = int(np.searchsorted(cum, q * tot, side="left"))
    if i >= len(EDGES_MIN) - 1:
        return float(EDGES_MIN[-1])          # inside the open-ended bin: reported as ">= 120"
    lo, hi = EDGES_MIN[i], EDGES_MIN[i + 1]
    before = cum[i - 1] if i > 0 else 0.0
    return float(lo + (q * tot - before) / counts[i] * (hi - lo))

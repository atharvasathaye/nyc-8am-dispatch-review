"""Semi-synthetic evaluation: plant known problems and known decoys into real component data.

Real data has no labels for "this was a genuine operational problem", so detection methods
are scored on planted cases whose truth is known by construction:

* performance problem (positive): every valid trip in a date x zone x daypart cell waits
  `delta` extra minutes. With S = sum of waits and Q = sum of squared waits (minutes), the
  shift is exact: S' = S + n*d and Q' = Q + 2*d*S + n*d^2.
* composition decoy (negative): the cell's slowest hour x company x WAV components get
  `factor` times as many trips with the same per-trip waits. The cell average rises, but no
  part of the service got slower, so a good detector should not escalate it.

Only the planted cells change; the rest of the real data stays as it is, so the methods are
also competing against real, unlabeled variation.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .detector import CELL, DetectorParams, detect

DELTAS = (1.0, 2.0, 3.0, 5.0)


@dataclass
class Plan:
    positives: pd.DataFrame   # CELL + delta_min
    decoys: pd.DataFrame      # CELL + factor


def choose(cells: pd.DataFrame, dates, rng: np.random.Generator, n_pos: int = 2, n_decoy: int = 2,
           factor: float = 3.0) -> Plan:
    pool = cells[cells["eligible"] & cells["request_date"].isin(dates)]
    pos, dec = [], []
    for _, day in pool.sort_values(CELL).groupby("request_date"):
        if len(day) < n_pos + n_decoy:
            continue
        idx = rng.choice(len(day), size=n_pos + n_decoy, replace=False)
        picked = day.iloc[idx][CELL]
        p = picked.iloc[:n_pos].copy()
        p["delta_min"] = rng.choice(DELTAS, size=len(p))
        d = picked.iloc[n_pos:].copy()
        d["factor"] = factor
        pos.append(p)
        dec.append(d)
    return Plan(pd.concat(pos, ignore_index=True), pd.concat(dec, ignore_index=True))


def apply(components: pd.DataFrame, plan: Plan, baseline_comp_means: pd.DataFrame) -> pd.DataFrame:
    k = components.copy()
    # positives: shift every valid trip by delta
    m = k.merge(plan.positives, on=CELL, how="left")["delta_min"].to_numpy()
    hit = ~np.isnan(m)
    d = np.nan_to_num(m)
    n, s = k["n_valid_wait"].to_numpy(), k["sum_wait_s"].to_numpy()
    k.loc[hit, "sum_wait_sq_min"] = (k["sum_wait_sq_min"].to_numpy() + 2 * d * s / 60.0 + n * d ** 2)[hit]
    k.loc[hit, "sum_wait_s"] = (s + n * d * 60.0)[hit]
    # decoys: scale up the components that are slower than the cell's own baseline
    key = CELL + ["hour_of_day", "license_num", "is_wav_request"]
    dk = k.merge(plan.decoys, on=CELL, how="left").merge(baseline_comp_means, on=key, how="left")
    slow = dk["factor"].notna() & (dk["comp_base_mean_min"] > dk["cell_base_mean_min"])
    f = np.where(slow, dk["factor"], 1.0)
    for c in ["n_requests", "n_valid_wait", "sum_wait_s", "sum_wait_sq_min", "n_long_wait",
              "n_tail_wait", "sum_tail_wait_s", "sum_tail_wait_sq_min", "n_excluded_wait"]:
        if c in k:
            k[c] = k[c].to_numpy() * f
    return k


def component_baselines(components: pd.DataFrame, params: DetectorParams) -> pd.DataFrame:
    """Per date, each component's and cell's own same-weekday baseline mean (used to pick the
    decoy's slow components without peeking at the decoy day itself)."""
    from .detector import COMP, _lagged_sum
    comp = components.groupby(["request_date", "daypart"] + COMP, observed=True)[
        ["n_valid_wait", "sum_wait_s"]].sum().reset_index()
    cb = _lagged_sum(comp, ["request_date", "daypart"] + COMP, ["n_valid_wait", "sum_wait_s"], params.baseline_weeks)
    cb["comp_base_mean_min"] = cb["sum_wait_s"] / cb["n_valid_wait"].where(cb["n_valid_wait"] > 0) / 60
    cell = components.groupby(CELL, observed=True)[["n_valid_wait", "sum_wait_s"]].sum().reset_index()
    cl = _lagged_sum(cell, CELL, ["n_valid_wait", "sum_wait_s"], params.baseline_weeks)
    cl["cell_base_mean_min"] = cl["sum_wait_s"] / cl["n_valid_wait"].where(cl["n_valid_wait"] > 0) / 60
    out = cb[["request_date", "daypart"] + COMP + ["comp_base_mean_min"]].merge(
        cl[CELL + ["cell_base_mean_min"]], on=CELL, how="left")
    return out


def run(components: pd.DataFrame, dates, start, seed: int, params: DetectorParams = DetectorParams(),
        n_pos: int = 2, n_decoy: int = 2, factor: float = 3.0):
    """Plant cases on `dates`, rerun the detector, return (cells_after, plan)."""
    rng = np.random.default_rng(seed)
    clean = detect(components, params, start=start)
    plan = choose(clean, dates, rng, n_pos, n_decoy, factor)
    cb = component_baselines(components, params)
    injected = apply(components, plan, cb)
    return detect(injected, params, start=start), plan

"""Exact two-factor decomposition of a change in late share into ride mix and within-cell
performance.

For cells c with ride shares w (summing to 1 in each period) and late rates r:

    late share  s = sum_c w_c * r_c
    mix         = sum_c (w1_c - w0_c) * (r1_c + r0_c) / 2
    within      = sum_c (r1_c - r0_c) * (w1_c + w0_c) / 2
    s1 - s0     = mix + within                         (exact on common support)

A cell present in only one period has no rate to compare. The decomposition is then done on
the common-support cells with their shares renormalised, and the part of the raw change that
the common support cannot explain is reported as `residual`, never hidden:

    raw change = mix + within + residual

Two cross-checks are offered: the same decomposition on a coarser grouping, and a
baseline-weighted (direct) standardisation, within_std = sum_c w0_c * (r1_c - r0_c).

`decompose` uses pandas. `decompose_plain` is a separate pure-Python implementation used to
validate the real aggregates (tests and `python -m dispatch_review.reliability.check`)."""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Decomposition:
    n0: int
    late0: int
    n1: int
    late1: int
    share0: float
    share1: float
    raw_change: float
    mix: float
    within: float
    residual: float
    within_std: float           # baseline-weighted standardisation
    common_share0: float        # share of baseline rides in common-support cells
    common_share1: float        # share of current rides in common-support cells
    n_cells: int
    n_common_cells: int

    def as_dict(self) -> dict:
        return asdict(self)

    @property
    def mix_share_of_change(self) -> float | None:
        return None if self.raw_change == 0 else self.mix / self.raw_change


def decompose(cells: pd.DataFrame) -> Decomposition:
    """cells: one row per cell with columns n0, late0, n1, late1 (counts)."""
    c = cells[["n0", "late0", "n1", "late1"]].astype(float)
    n0, l0, n1, l1 = c["n0"].sum(), c["late0"].sum(), c["n1"].sum(), c["late1"].sum()
    s0 = l0 / n0 if n0 else np.nan
    s1 = l1 / n1 if n1 else np.nan
    common = c[(c["n0"] > 0) & (c["n1"] > 0)]
    cn0, cn1 = common["n0"].sum(), common["n1"].sum()
    if cn0 == 0 or cn1 == 0:
        mix = within = within_std = np.nan
        residual = s1 - s0
    else:
        w0, w1 = common["n0"] / cn0, common["n1"] / cn1
        r0, r1 = common["late0"] / common["n0"], common["late1"] / common["n1"]
        mix = float(((w1 - w0) * (r1 + r0) / 2).sum())
        within = float(((r1 - r0) * (w1 + w0) / 2).sum())
        within_std = float((w0 * (r1 - r0)).sum())
        residual = float((s1 - s0) - mix - within)
    return Decomposition(
        n0=int(n0), late0=int(l0), n1=int(n1), late1=int(l1),
        share0=float(s0), share1=float(s1), raw_change=float(s1 - s0),
        mix=float(mix), within=float(within), residual=float(residual), within_std=float(within_std),
        common_share0=float(cn0 / n0) if n0 else np.nan, common_share1=float(cn1 / n1) if n1 else np.nan,
        n_cells=len(c), n_common_cells=len(common),
    )


def decompose_plain(rows: list[tuple[float, float, float, float]]) -> dict:
    """Independent implementation over plain tuples (n0, late0, n1, late1). No pandas, no numpy."""
    n0 = sum(r[0] for r in rows)
    l0 = sum(r[1] for r in rows)
    n1 = sum(r[2] for r in rows)
    l1 = sum(r[3] for r in rows)
    common = [r for r in rows if r[0] > 0 and r[2] > 0]
    cn0 = sum(r[0] for r in common)
    cn1 = sum(r[2] for r in common)
    mix = within = 0.0
    for a0, b0, a1, b1 in common:
        wa, wb = a0 / cn0, a1 / cn1
        ra, rb = b0 / a0, b1 / a1
        mix += (wb - wa) * (rb + ra) / 2.0
        within += (rb - ra) * (wb + wa) / 2.0
    raw = l1 / n1 - l0 / n0
    return {"raw_change": raw, "mix": mix, "within": within, "residual": raw - mix - within}


def decompose_groups(df: pd.DataFrame, group: list[str], cell: list[str]) -> pd.DataFrame:
    """Decompose separately for each group (e.g. each zone-week), cells given by `cell`.
    df has the group and cell keys plus n0, late0, n1, late1."""
    out = []
    for key, g in df.groupby(group, sort=True):
        d = decompose(g.groupby(cell, as_index=False)[["n0", "late0", "n1", "late1"]].sum())
        out.append({**dict(zip(group, key if isinstance(key, tuple) else (key,))), **d.as_dict()})
    return pd.DataFrame(out)


def within_standard_error(cells: pd.DataFrame) -> float:
    """Binomial standard error of the within effect, treating cell rates as independent:
    var = sum_c wbar_c^2 * (r1(1-r1)/n1 + r0(1-r0)/n0) on common-support cells."""
    c = cells.loc[(cells["n0"] > 0) & (cells["n1"] > 0), ["n0", "late0", "n1", "late1"]].astype(float)
    if c.empty:
        return float("nan")
    w = (c["n0"] / c["n0"].sum() + c["n1"] / c["n1"].sum()) / 2
    r0, r1 = c["late0"] / c["n0"], c["late1"] / c["n1"]
    var = (w ** 2 * (r1 * (1 - r1) / c["n1"] + r0 * (1 - r0) / c["n0"])).sum()
    return float(np.sqrt(var))

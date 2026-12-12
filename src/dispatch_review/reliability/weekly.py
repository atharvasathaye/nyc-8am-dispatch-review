"""Weekly alert candidates: for each complete Monday-Sunday week and zone, the late share
against the 8 preceding weeks, split into ride mix and within-cell performance.

Cells inside a zone are time band x provider (10 bands x providers). A zone is ranked only when
it has at least SUPPORT[0] rides in the week and SUPPORT[1] in the 8 baseline weeks."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import contract as C
from .decompose import decompose_groups

CELL = ["band", "provider"]


def weeks(cells: pd.DataFrame) -> list[pd.Timestamp]:
    return sorted(cells["period"].unique())


def baseline_cells(cells: pd.DataFrame, week: pd.Timestamp, n_weeks: int = C.WEEKLY_BASELINE_WEEKS,
                   include_current: bool = False) -> pd.DataFrame:
    """Pooled counts over the n_weeks before `week` (or ending with it)."""
    end = week + pd.Timedelta(days=7) if include_current else week
    start = end - pd.Timedelta(weeks=n_weeks)
    b = cells[(cells["period"] >= start) & (cells["period"] < end)]
    return b.groupby(["zone", *CELL], as_index=False)[["n", "late"]].sum()


def week_pairs(cells: pd.DataFrame, week: pd.Timestamp) -> pd.DataFrame:
    """Cell table for one decision week: n0/late0 = 8-week baseline, n1/late1 = the week."""
    b = baseline_cells(cells, week).rename(columns={"n": "n0", "late": "late0"})
    cur = cells[cells["period"] == week].drop(columns="period").rename(columns={"n": "n1", "late": "late1"})
    m = b.merge(cur, on=["zone", *CELL], how="outer").fillna(0)
    m[["n0", "late0", "n1", "late1"]] = m[["n0", "late0", "n1", "late1"]].astype(float)
    m.insert(0, "week", week)
    return m


def candidates(cells: pd.DataFrame, week: pd.Timestamp, support=C.SUPPORT) -> pd.DataFrame:
    """One row per zone for a decision week: raw change, mix, within, standard error, counts."""
    pairs = week_pairs(cells, week)
    d = decompose_groups(pairs, ["week", "zone"], CELL)
    # binomial standard error of the within effect (current-week weights for the excess count)
    p = pairs[(pairs["n0"] > 0) & (pairs["n1"] > 0)].copy()
    p["r0"] = p["late0"] / p["n0"]
    p["r1"] = p["late1"] / p["n1"]
    p["excess"] = p["late1"] - p["n1"] * p["r0"]
    p["var"] = p["n1"] ** 2 * (p["r1"] * (1 - p["r1"]) / p["n1"] + p["r0"] * (1 - p["r0"]) / p["n0"])
    ex = p.groupby("zone", as_index=False).agg(excess_late=("excess", "sum"), excess_var=("var", "sum"))
    d = d.merge(ex, on="zone", how="left")
    d["excess_late"] = d["excess_late"].fillna(0.0)
    d["excess_se"] = np.sqrt(d["excess_var"].fillna(0.0))
    d["eligible"] = (d["n1"] >= support[0]) & (d["n0"] >= support[1])
    return d.drop(columns="excess_var")


def all_candidates(cells: pd.DataFrame, support=C.SUPPORT, first_index: int = C.WEEKLY_BASELINE_WEEKS) -> pd.DataFrame:
    ws = weeks(cells)
    return pd.concat([candidates(cells, w, support) for w in ws[first_index:]], ignore_index=True)


def outcomes(cells: pd.DataFrame, week: pd.Timestamp) -> pd.DataFrame:
    """Next week's excess late pickups per zone, against reference rates frozen at the end of
    the decision week (the 8 weeks ending with it). Cells without a reference rate use the
    zone's pooled reference rate; zones without any reference are left out."""
    ref = baseline_cells(cells, week, include_current=True)
    zone_ref = ref.groupby("zone", as_index=False)[["n", "late"]].sum()
    zone_ref["zone_rate"] = zone_ref["late"] / zone_ref["n"]
    ref["rate"] = ref["late"] / ref["n"]
    nxt = cells[cells["period"] == week + pd.Timedelta(days=7)]
    m = nxt.merge(ref[["zone", *CELL, "rate"]], on=["zone", *CELL], how="left") \
           .merge(zone_ref[["zone", "zone_rate"]], on="zone", how="inner")
    m["rate"] = m["rate"].fillna(m["zone_rate"])
    m["expected"] = m["n"] * m["rate"]
    o = m.groupby("zone", as_index=False).agg(next_n=("n", "sum"), next_late=("late", "sum"),
                                              next_expected=("expected", "sum"))
    o["next_excess"] = o["next_late"] - o["next_expected"]
    o["next_effect_pp"] = 100 * o["next_excess"] / o["next_n"]
    o["week"] = week
    return o

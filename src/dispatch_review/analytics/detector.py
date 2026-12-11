"""Pandas re-implementation of the production problem detector (rpt_zone_daypart_problems +
rpt_daily_priorities), parameterised so experiments can vary every threshold.

For each date x zone x daypart cell:
  baseline            = same weekday, previous `baseline_weeks` weeks (dates d-7, d-14, ...)
  expected (mix-adj.) = sum_k n_k * baseline_mean_k / sum_k n_k over hour x company x WAV components
  mix effect          = expected - baseline mean          (composition change, not performance)
  performance effect  = actual mean - expected            (what operations can act on)
  z                   = performance effect / Welch SE of (today's mean - baseline mean)
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

CELL = ["request_date", "location_id", "daypart"]
COMP = ["location_id", "hour_of_day", "license_num", "is_wav_request"]
UNKNOWN_ZONES = (264, 265)


@dataclass(frozen=True)
class DetectorParams:
    baseline_weeks: int = 4
    min_trips: int = 30
    flag_min_excess_minutes: float = 1.0
    flag_min_z: float = 2.0
    include_tail_to_60: bool = False   # sensitivity: count waits in (45, 60] min as valid
    weights: dict = field(default_factory=lambda: {"severity": 0.35, "volume": 0.25,
                                                    "persistence": 0.25, "confidence": 0.15})
    severity_cap_minutes: float = 5.0
    volume_cap_trips: float = 2000.0
    confidence_cap_z: float = 6.0
    persistence_window_days: int = 7


def _measures(k: pd.DataFrame, include_tail: bool) -> pd.DataFrame:
    k = k.copy()
    if include_tail:
        k["n_valid_wait"] = k["n_valid_wait"] + k["n_tail_wait"]
        k["sum_wait_s"] = k["sum_wait_s"] + k["sum_tail_wait_s"]
        k["sum_wait_sq_min"] = k["sum_wait_sq_min"] + k["sum_tail_wait_sq_min"]
        k["n_excluded_wait"] = k["n_excluded_wait"] - k["n_tail_wait"]
    return k


def _lagged_sum(df: pd.DataFrame, keys: list[str], cols: list[str], weeks: int,
                offsets: list[int] | None = None) -> pd.DataFrame:
    """Sum `cols` over earlier dates (default: the same weekday in the previous `weeks` weeks),
    plus the number of such days present. Returned on the *target* date."""
    parts = []
    for off in (offsets or [7 * w for w in range(1, weeks + 1)]):
        p = df[keys + cols].copy()
        p["request_date"] = p["request_date"] + pd.Timedelta(days=off)
        p["_days"] = 1
        parts.append(p)
    lagged = pd.concat(parts, ignore_index=True)
    return lagged.groupby(keys, observed=True, sort=False)[cols + ["_days"]].sum().reset_index()


def detect(components: pd.DataFrame, params: DetectorParams = DetectorParams(),
           start=None) -> pd.DataFrame:
    """Return one row per cell with baseline, decomposition, z and flag.

    `components` must cover `baseline_weeks` weeks before `start` so baselines are complete.
    """
    k = _measures(components, params.include_tail_to_60)
    num = ["n_requests", "n_valid_wait", "sum_wait_s", "sum_wait_sq_min"]
    cell = k.groupby(CELL, observed=True, sort=False)[num + ["n_excluded_wait"]].sum().reset_index()

    base = _lagged_sum(cell, CELL, num, params.baseline_weeks).rename(columns={
        "n_requests": "base_n_requests", "n_valid_wait": "base_n_valid", "sum_wait_s": "base_sum_wait_s",
        "sum_wait_sq_min": "base_sum_wait_sq_min", "_days": "base_n_days"})
    cell = cell.merge(base, on=CELL, how="left")
    cell["base_n_days"] = cell["base_n_days"].fillna(0)

    comp = k.groupby(["request_date", "daypart"] + COMP, observed=True, sort=False)[
        ["n_valid_wait", "sum_wait_s"]].sum().reset_index()
    comp_base = _lagged_sum(comp, ["request_date", "daypart"] + COMP, ["n_valid_wait", "sum_wait_s"],
                            params.baseline_weeks).rename(columns={"n_valid_wait": "bk_n", "sum_wait_s": "bk_s"})
    comp = comp[comp["n_valid_wait"] > 0].merge(comp_base.drop(columns="_days"),
                                                 on=["request_date", "daypart"] + COMP, how="left")
    comp["base_k_mean_min"] = comp["bk_s"] / comp["bk_n"].where(comp["bk_n"] > 0) / 60.0

    if start is not None:
        start = pd.Timestamp(start)
        cell = cell[cell["request_date"] >= start]
        comp = comp[comp["request_date"] >= start]

    n = cell["n_valid_wait"].where(cell["n_valid_wait"] > 0)
    cell["wait_mean_min"] = cell["sum_wait_s"] / n / 60.0
    cell["wait_sd_min"] = np.sqrt(np.maximum(cell["sum_wait_sq_min"] / n - cell["wait_mean_min"] ** 2, 0))
    bn = cell["base_n_valid"].where(cell["base_n_valid"] > 0)
    cell["base_wait_mean_min"] = cell["base_sum_wait_s"] / bn / 60.0
    base_var = np.maximum(cell["base_sum_wait_sq_min"] / bn - cell["base_wait_mean_min"] ** 2, 0)
    cell["base_requests_per_day"] = cell["base_n_requests"] / cell["base_n_days"]

    comp = comp.merge(cell[CELL + ["base_wait_mean_min"]], on=CELL, how="inner")
    comp["k_expected"] = comp["base_k_mean_min"].fillna(comp["base_wait_mean_min"])
    comp["w_exp"] = comp["n_valid_wait"] * comp["k_expected"]
    comp["n_cov"] = comp["n_valid_wait"].where(comp["base_k_mean_min"].notna(), 0)
    mix = comp.groupby(CELL, observed=True, sort=False).agg(
        w_exp=("w_exp", lambda s: s.sum(min_count=1)), n_all=("n_valid_wait", "sum"),
        n_cov=("n_cov", "sum")).reset_index()
    # sum of products with any missing expectation is missing, as in SQL
    has_null = comp.groupby(CELL, observed=True, sort=False)["k_expected"].apply(lambda s: s.isna().any())
    mix = mix.merge(has_null.rename("_has_null").reset_index(), on=CELL)
    mix["expected_mix_wait_min"] = (mix["w_exp"] / mix["n_all"]).where(~mix["_has_null"])
    mix["mix_coverage"] = mix["n_cov"] / mix["n_all"]
    cell = cell.merge(mix[CELL + ["expected_mix_wait_min", "mix_coverage"]], on=CELL, how="left")

    cell["excess_wait_min"] = cell["wait_mean_min"] - cell["base_wait_mean_min"]
    cell["mix_effect_min"] = cell["expected_mix_wait_min"] - cell["base_wait_mean_min"]
    cell["performance_effect_min"] = cell["wait_mean_min"] - cell["expected_mix_wait_min"]
    cell["effect_se_min"] = np.sqrt(cell["wait_sd_min"] ** 2 / n + base_var / bn)
    cell["performance_z"] = cell["performance_effect_min"] / cell["effect_se_min"].where(cell["effect_se_min"] > 0)
    cell["demand_change_pct"] = cell["n_requests"] / cell["base_requests_per_day"] - 1
    cell["excess_rider_minutes"] = cell["performance_effect_min"].clip(lower=0) * cell["n_valid_wait"]
    cell["eligible"] = (~cell["location_id"].isin(UNKNOWN_ZONES)) & (cell["base_n_days"] >= 2) \
        & (cell["n_valid_wait"] >= params.min_trips)
    cell["is_flagged"] = cell["eligible"] & (cell["performance_effect_min"] >= params.flag_min_excess_minutes) \
        & (cell["performance_z"] >= params.flag_min_z)
    return cell


def score(cells: pd.DataFrame, params: DetectorParams = DetectorParams()) -> pd.DataFrame:
    """Priority score for flagged cells (same formula as rpt_daily_priorities)."""
    c = cells.sort_values(CELL).copy()
    w = params.persistence_window_days
    flags = c.loc[c["is_flagged"], CELL]
    parts = []
    for lag in range(w):
        p = flags.copy()
        p["request_date"] = p["request_date"] + pd.Timedelta(days=lag)
        parts.append(p)
    pers = pd.concat(parts).groupby(["request_date", "location_id", "daypart"]).size().rename("flagged_days_in_window")
    c = c.merge(pers.reset_index(), on=CELL, how="left")
    c["flagged_days_in_window"] = c["flagged_days_in_window"].fillna(0)
    f = c[c["is_flagged"]].copy()
    f["severity_score"] = (f["performance_effect_min"].clip(lower=0) / params.severity_cap_minutes).clip(upper=1)
    f["volume_score"] = (np.log1p(f["n_valid_wait"]) / np.log1p(params.volume_cap_trips)).clip(upper=1)
    f["persistence_score"] = f["flagged_days_in_window"] / w
    f["confidence_score"] = (f["performance_z"].clip(lower=0) / params.confidence_cap_z).clip(upper=1)
    f["confidence_score"] *= 1 - (f["n_excluded_wait"] / f["n_requests"]).fillna(0)
    wt = params.weights
    f["priority_score"] = (wt["severity"] * f["severity_score"] + wt["volume"] * f["volume_score"]
                           + wt["persistence"] * f["persistence_score"] + wt["confidence"] * f["confidence_score"])
    f = f.sort_values(["request_date", "priority_score", "excess_rider_minutes"], ascending=[True, False, False])
    f["priority_rank"] = f.groupby("request_date").cumcount() + 1
    return f


def top_n(scored: pd.DataFrame, n: int = 5) -> pd.DataFrame:
    return scored[scored["priority_rank"] <= n]

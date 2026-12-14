"""Ranking methods compared on the same cells. Each returns a score (higher = investigate
first) for eligible cells; NaN means the method would not list the cell."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd

from . import features as feats
from .detector import CELL, DetectorParams, score


def highest_wait(c, **_):
    return c["wait_mean_min"]


def biggest_increase(c, **_):
    return c["excess_wait_min"]


def increase_z(c, **_):
    return c["excess_wait_min"] / c["effect_se_min"]


def excess_rider_minutes_raw(c, **_):
    return c["excess_wait_min"].clip(lower=0) * c["n_valid_wait"]


def mix_adjusted_z(c, **_):
    return c["performance_z"]


def trailing_z(c, frame=None, **_):
    """(today - the cell's trailing 28-day mean, all weekdays) / Welch standard error."""
    h = frame.set_index(CELL).reindex(c.set_index(CELL).index)
    se = np.sqrt(h["wait_sd_min"] ** 2 / h["n_valid_wait"] + h["trailing_28d_sd_min"] ** 2 / h["trailing_28d_n"])
    return pd.Series(((h["wait_mean_min"] - h["trailing_28d_mean_min"]) / se).to_numpy(), index=c.index)


def model_residual_z(c, frame=None, model=None, sigma2=None, **_):
    f = frame.set_index(CELL).reindex(c.set_index(CELL).index)
    pred = model.predict(feats.matrix(f.reset_index()))
    var = sigma2 + (f["wait_sd_min"].to_numpy() ** 2) / f["n_valid_wait"].to_numpy()
    return pd.Series((f["wait_mean_min"].to_numpy() - pred) / np.sqrt(var), index=c.index)


def isolation_forest(c, frame=None, iforest=None, **_):
    x = _iforest_x(frame.set_index(CELL).reindex(c.set_index(CELL).index))
    return pd.Series(-iforest.score_samples(x), index=c.index)


def _iforest_x(f):
    cols = ["wait_mean_min", "excess_wait_min", "performance_effect_min", "performance_z", "demand_change_pct",
            "log_n_requests"]
    return f[cols].fillna(0).to_numpy()


def fit_iforest(frame: pd.DataFrame, seed: int = 0):
    from sklearn.ensemble import IsolationForest
    return IsolationForest(n_estimators=300, random_state=seed).fit(_iforest_x(frame))


METHODS: dict[str, Callable[..., Any]] = {
    "highest_wait": highest_wait,
    "biggest_increase": biggest_increase,
    "increase_z (no mix adjustment)": increase_z,
    "excess_rider_minutes (no mix adjustment)": excess_rider_minutes_raw,
    "trailing_28d_z (all weekdays)": trailing_z,
    "isolation_forest": isolation_forest,
    "mix_adjusted_z": mix_adjusted_z,
    "lightgbm_residual_z": model_residual_z,
}
REQUIRES = {
    "trailing_28d_z (all weekdays)": ("frame",),
    "isolation_forest": ("frame", "iforest"),
    "lightgbm_residual_z": ("frame", "model", "sigma2"),
}
PRODUCTION = "priority_score (production)"


def rank(cells: pd.DataFrame, top: int = 5, params: DetectorParams = DetectorParams(), start=None,
         **ctx) -> dict[str, pd.DataFrame]:
    """Top-`top` list per date (on or after `start`) for every method. Pass the full cell
    history: the production score's persistence term looks back seven days."""
    keep = cells["request_date"] >= pd.Timestamp(start) if start is not None else slice(None)
    el = cells[keep]
    el = el[el["eligible"]].copy()
    out = {}
    for name, fn in METHODS.items():
        if any(ctx.get(req) is None for req in REQUIRES.get(name, ())):
            continue
        s = fn(el, **ctx)
        r = el.assign(_s=np.asarray(s, dtype=float)).dropna(subset=["_s"])
        r = r.sort_values(["request_date", "_s"], ascending=[True, False])
        r["rank"] = r.groupby("request_date").cumcount() + 1
        out[name] = r[r["rank"] <= top][CELL + ["rank", "_s"]]
    sc = score(cells, params)
    if start is not None:
        sc = sc[sc["request_date"] >= pd.Timestamp(start)]
    out[PRODUCTION] = sc[sc["priority_rank"] <= top][CELL + ["priority_rank", "priority_score"]].rename(
        columns={"priority_rank": "rank", "priority_score": "_s"})
    return out

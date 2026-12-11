"""Features for the expected-wait models.

Leakage rule: a cell's features may use (a) anything from earlier dates and (b) same-day
context that an operations manager has at 8 AM the next morning and that is not the outcome
itself: request volume and its hour/company mix, weather, holidays, dropoff counts. Same-day
waits, dispatch times and boarding times are outcomes and are never features.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .detector import CELL, _lagged_sum

CATEGORICAL = ["location_id", "daypart", "borough"]
# fixed category lists so frames built at different times encode identically
CATEGORIES = {
    "location_id": list(range(1, 266)),
    "daypart": ["overnight", "am_peak", "midday", "pm_peak", "evening"],
    "borough": ["Bronx", "Brooklyn", "EWR", "Manhattan", "Queens", "Staten Island", "Unknown", "N/A"],
}
NUMERIC = [
    "base_wait_mean_min", "expected_mix_wait_min", "mix_effect_min", "mix_coverage", "base_n_days",
    "last_week_mean_min", "yesterday_mean_min", "trailing_7d_mean_min", "trailing_28d_mean_min",
    "trailing_28d_sd_min", "log_n_requests", "demand_change_pct", "share_lyft", "share_wav",
    "share_airport_fee", "supply_ratio", "precip_mm", "max_hourly_precip_mm", "snowfall_cm",
    "avg_temp_c", "n_wet_hours", "day_of_week", "is_holiday", "is_weekend", "is_airport",
]


def history(cells: pd.DataFrame) -> pd.DataFrame:
    """Trailing means of each cell's own daily mean wait (earlier dates only)."""
    num = ["n_valid_wait", "sum_wait_s", "sum_wait_sq_min"]
    out = cells[CELL].copy()
    for name, offsets in {"yesterday": [1], "last_week": [7], "trailing_7d": list(range(1, 8)),
                          "trailing_28d": list(range(1, 29))}.items():
        lag = _lagged_sum(cells, CELL, num, 0, offsets=offsets)
        n = lag["n_valid_wait"].where(lag["n_valid_wait"] > 0)
        lag[f"{name}_mean_min"] = lag["sum_wait_s"] / n / 60.0
        keep = [f"{name}_mean_min"]
        if name == "trailing_28d":
            lag["trailing_28d_sd_min"] = np.sqrt(np.maximum(lag["sum_wait_sq_min"] / n - lag["trailing_28d_mean_min"] ** 2, 0))
            lag["trailing_28d_n"] = lag["n_valid_wait"]
            keep += ["trailing_28d_sd_min", "trailing_28d_n"]
        out = out.merge(lag[CELL + keep], on=CELL, how="left")
    return out


def build(cells: pd.DataFrame, context: pd.DataFrame) -> pd.DataFrame:
    """Join detector output, history and same-day context into one modelling frame."""
    f = cells.merge(history(cells), on=CELL, how="left")
    ctx_cols = ["request_date", "location_id", "daypart", "day_of_week", "is_weekend", "is_holiday",
                "n_requests_lyft", "n_requests_wav", "n_airport_fee", "supply_ratio", "precip_mm",
                "max_hourly_precip_mm", "snowfall_cm", "avg_temp_c", "n_wet_hours", "borough", "is_airport"]
    f = f.merge(context[ctx_cols], on=CELL, how="left")
    nreq = f["n_requests"].where(f["n_requests"] > 0)
    f["log_n_requests"] = np.log1p(f["n_requests"])
    f["share_lyft"] = f["n_requests_lyft"].fillna(0) / nreq
    f["share_wav"] = f["n_requests_wav"].fillna(0) / nreq
    f["share_airport_fee"] = f["n_airport_fee"].fillna(0) / nreq
    for c in ["is_holiday", "is_weekend", "is_airport"]:
        f[c] = f[c].astype(float)
    return f


def matrix(frame: pd.DataFrame) -> pd.DataFrame:
    """Model input with fixed category encodings (frames built at different times or
    re-indexed must encode identically)."""
    x = frame[CATEGORICAL + NUMERIC].copy()
    for c in CATEGORICAL:
        x[c] = pd.Categorical(x[c].astype(object), categories=CATEGORIES[c])
    return x

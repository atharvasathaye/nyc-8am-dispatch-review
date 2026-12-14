"""Expected-wait models compared with chronological validation.

Every model answers the same question for each date x zone x daypart cell: "given what we
knew at 8 AM, what average wait should this cell have had?" A better expected value means a
sharper residual, which is what problem detection ranks on.

Accuracy metric: trip-weighted MAE of the cell mean wait on eligible cells. Because each
observed cell mean is itself an average of n noisy trips, no model can beat the sampling-noise
floor E|e| = sqrt(2/pi) * sd / sqrt(n). The floor turns "5x better than baseline" into a
checkable statement: the largest possible improvement factor is baseline MAE / floor.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import features as feats

BASELINES = {
    "yesterday": "yesterday_mean_min",
    "same_weekday_last_week": "last_week_mean_min",
    "trailing_28d": "trailing_28d_mean_min",
    "same_weekday_4wk (production baseline)": "base_wait_mean_min",
    "mix_adjusted_4wk (production expectation)": "expected_mix_wait_min",
}


@dataclass
class Split:
    train_start: pd.Timestamp
    val_start: pd.Timestamp
    test_start: pd.Timestamp
    end: pd.Timestamp

    def window(self, frame: pd.DataFrame, name: str) -> pd.DataFrame:
        d = frame["request_date"]
        lo, hi = {"train": (self.train_start, self.val_start), "validation": (self.val_start, self.test_start),
                  "test": (self.test_start, self.end + pd.Timedelta(days=1))}[name]
        return frame[(d >= lo) & (d < hi)]

    def as_dict(self) -> dict:
        return {k: str(v.date()) for k, v in self.__dict__.items()}


def make_split(dates: pd.Series, warmup_weeks: int, val_weeks: int, test_weeks: int) -> Split:
    first, last = dates.min(), dates.max()
    test_start = last - pd.Timedelta(weeks=test_weeks) + pd.Timedelta(days=1)
    val_start = test_start - pd.Timedelta(weeks=val_weeks)
    train_start = first + pd.Timedelta(weeks=warmup_weeks)
    if train_start >= val_start:
        raise ValueError("not enough history for warm-up + train + validation + test")
    return Split(train_start, val_start, test_start, last)


def wmae(y, yhat, w) -> float:
    m = ~(np.isnan(y) | np.isnan(yhat))
    return float(np.sum(w[m] * np.abs(y[m] - yhat[m])) / np.sum(w[m]))


def noise_floor(frame: pd.DataFrame) -> float:
    w = frame["n_valid_wait"].to_numpy()
    e = np.sqrt(2 / np.pi) * frame["wait_sd_min"].to_numpy() / np.sqrt(w)
    return float(np.sum(w * e) / np.sum(w))


def _xy(frame):
    return feats.matrix(frame), frame["wait_mean_min"].to_numpy(), frame["n_valid_wait"].to_numpy()


def fit_lightgbm(train: pd.DataFrame, val: pd.DataFrame, seed: int = 0):
    import lightgbm as lgb
    xt, yt, wt = _xy(train)
    xv, yv, wv = _xy(val)
    model = lgb.LGBMRegressor(n_estimators=2000, learning_rate=0.03, num_leaves=31, min_child_samples=40,
                              subsample=0.8, subsample_freq=1, colsample_bytree=0.8, reg_lambda=1.0,
                              random_state=seed, deterministic=True, force_row_wise=True, verbose=-1)
    model.fit(xt, yt, sample_weight=wt, eval_X=(xv,), eval_y=(yv,), eval_sample_weight=[wv], eval_metric="l1",
              callbacks=[lgb.early_stopping(100, verbose=False)])
    return model


def fit_ridge(train: pd.DataFrame):
    from sklearn.compose import ColumnTransformer
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import OneHotEncoder, StandardScaler
    pre = ColumnTransformer([
        ("cat", OneHotEncoder(handle_unknown="ignore", min_frequency=20), ["daypart", "borough"]),
        ("num", make_pipeline(SimpleImputer(strategy="median", add_indicator=True), StandardScaler()), feats.NUMERIC),
    ])
    model = make_pipeline(pre, Ridge(alpha=10.0))
    x, y, w = _xy(train)
    model.fit(x, y, ridge__sample_weight=w)
    return model


def compare(frame: pd.DataFrame, split: Split, eligible_col: str = "eligible", seed: int = 0) -> dict:
    """Fit on train (early stopping on validation), score everything on validation and test."""
    data = frame[frame[eligible_col] & frame["wait_mean_min"].notna()]
    train, val, test = (split.window(data, n) for n in ("train", "validation", "test"))
    lgbm = fit_lightgbm(train, val, seed)
    ridge = fit_ridge(train)
    results = {"split": split.as_dict(), "n_cells": {"train": len(train), "validation": len(val), "test": len(test)},
               "windows": {}}
    for name, part in (("validation", val), ("test", test)):
        y, w = part["wait_mean_min"].to_numpy(), part["n_valid_wait"].to_numpy()
        preds = {k: part[c].to_numpy() for k, c in BASELINES.items()}
        preds["ridge"] = ridge.predict(feats.matrix(part))
        preds["lightgbm"] = lgbm.predict(feats.matrix(part))
        rows = []
        for k, p in preds.items():
            covered = ~np.isnan(p)
            rows.append({"model": k, "wmae_min": wmae(y, p, w), "coverage": float(covered.mean())})
        floor = noise_floor(part)
        results["windows"][name] = {"noise_floor_wmae_min": floor, "models": rows}
    results["lightgbm_best_iteration"] = int(lgbm.best_iteration_ or 0)  # type: ignore[assignment]
    imp = pd.Series(lgbm.booster_.feature_importance("gain"), index=lgbm.booster_.feature_name())
    results["lightgbm_top_features"] = (imp / imp.sum()).sort_values(ascending=False).head(10).round(4).to_dict()
    results["_models"] = {"lightgbm": lgbm, "ridge": ridge}
    return results


def residual_scale(model, val: pd.DataFrame) -> float:
    """Model error beyond sampling noise, estimated on validation: var(resid) - mean(sd^2/n)."""
    y = val["wait_mean_min"].to_numpy()
    r = y - model.predict(feats.matrix(val))
    w = val["n_valid_wait"].to_numpy()
    samp = val["wait_sd_min"].to_numpy() ** 2 / w
    return float(max(np.average(r ** 2, weights=w) - np.average(samp, weights=w), 1e-4))

"""Second round of the Monday-five replay: forecasting rankings.

The first round ranked zones by what happened last week. This round tries to forecast next week's
excess late rides per zone from the history available at the decision week, and ranks by the
forecast. The outcome, the eligible zones, the capacity and the dev / holdout split are the same as
in replay.py, so the numbers are comparable.

Leakage rules:
  * features for decision week t use candidate rows for weeks <= t only;
  * a model scored at t is fitted on rows for decision weeks <= t-1, whose outcome (week t's
    excess) is complete when the week-t decision is made;
  * the method to carry forward is chosen on development weeks only.

Honest caveat recorded in the output: the round-one holdout results were seen before this round
was built, so the holdout is no longer blind for round two. Selection still uses dev weeks only."""
from __future__ import annotations

import json
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

from . import contract as C
from .replay import paired_bootstrap, split
from .weekly import outcomes, weeks

MIN_TRAIN_WEEKS = 4
BASELINES = ["highest_volume", "last_week_excess"]
FEATURES = ["n1", "n0", "share1", "share0", "raw_change", "mix", "within", "eff", "excess_late",
            "excess_se", "lag1", "lag2", "lag3", "roll4", "n_growth", "past_target1", "past_target_ewm",
            "borough_code", "city_eff"]


def panel(cells: pd.DataFrame, cand: pd.DataFrame) -> pd.DataFrame:
    """One row per (decision week, zone) with features known at that week and the outcome."""
    c = cand.copy()
    c["week"] = pd.to_datetime(c["week"])
    c = c.sort_values(["zone", "week"]).reset_index(drop=True)
    g = c.groupby("zone")
    c["eff"] = c["excess_late"] / c["n1"].where(c["n1"] > 0)
    for i in (1, 2, 3):
        prev = g["week"].shift(i)
        lag = g["excess_late"].shift(i)
        c[f"lag{i}"] = lag.where(prev == c["week"] - pd.Timedelta(weeks=i))   # only consecutive weeks
    c["roll4"] = g["excess_late"].transform(lambda s: s.rolling(4, min_periods=1).mean())
    c["n_growth"] = c["n1"] / g["n1"].shift(1)
    for h in (1, 2, 4):
        c[f"ewm_excess_h{h}"] = g["excess_late"].transform(lambda s, h=h: s.ewm(halflife=h).mean())
    c["borough_code"] = c["borough"].astype("category").cat.codes

    ws = set(weeks(cells))
    outs = [outcomes(cells, w) for w in sorted(c["week"].unique()) if w + pd.Timedelta(days=7) in ws]
    o = pd.concat(outs, ignore_index=True)[["week", "zone", "next_excess", "next_n"]]
    o["week"] = pd.to_datetime(o["week"])
    c = c.merge(o, on=["week", "zone"], how="left")
    # the outcome of decision week t-1 is known when deciding at week t
    c = c.sort_values(["zone", "week"]).reset_index(drop=True)
    g = c.groupby("zone")
    prev_week = g["week"].shift(1)
    c["past_target1"] = g["next_excess"].shift(1).where(prev_week == c["week"] - pd.Timedelta(weeks=1))
    c["past_target_ewm"] = g["next_excess"].transform(lambda s: s.shift(1).ewm(halflife=2).mean())
    # city-wide like-for-like effect among eligible zones this week, and an empirical-Bayes weight
    e = c[c["eligible"]]
    city = e.groupby("week").agg(ex=("excess_late", "sum"), n=("n1", "sum"))
    c["city_eff"] = c["week"].map(city["ex"] / city["n"])
    se2 = (c["excess_se"] / c["n1"].where(c["n1"] > 0)) ** 2
    tau2 = e.groupby("week").apply(
        lambda g: max(float((g["excess_late"] / g["n1"]).var(ddof=1) - ((g["excess_se"] / g["n1"]) ** 2).mean()), 1e-12),
        include_groups=False)
    c["eb_weight"] = c["week"].map(tau2) / (c["week"].map(tau2) + se2)
    return c


def _lgbm(kind: str):
    import lightgbm as lgb
    if kind == "ranker":
        return lgb.LGBMRanker(n_estimators=200, learning_rate=0.05, num_leaves=15, min_child_samples=20,
                              random_state=C.RANDOM_SEED, n_jobs=1, deterministic=True, verbose=-1)
    return lgb.LGBMRegressor(objective="huber" if kind == "lgbm_huber" else "regression", n_estimators=300,
                             learning_rate=0.03, num_leaves=15, min_child_samples=40, subsample=0.8,
                             subsample_freq=1, colsample_bytree=0.8, random_state=C.RANDOM_SEED, n_jobs=1,
                             deterministic=True, verbose=-1)


def _ridge():
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    return make_pipeline(StandardScaler(), Ridge(alpha=10.0))


def model_scores(p: pd.DataFrame, kind: str) -> pd.Series:
    """Walk-forward model score for every eligible row of each week, fitted only on rows from earlier
    decision weeks (their outcome is complete by then). NaN where there is too little history.

    lgbm, lgbm_huber, ridge   forecast next week's excess late rides
    eff_lgbm, eff_ridge       forecast next week's excess per ride (weighted by volume), times volume
    ranker                    LightGBM lambdarank on within-week quintiles of next week's excess"""
    out = pd.Series(np.nan, index=p.index)
    X = p[FEATURES].astype(float)
    if "ridge" in kind:
        X = X.fillna(0.0)
    for w in sorted(p["week"].unique()):
        train = p[(p["week"] < w) & p["eligible"] & p["next_excess"].notna() & (p["next_n"] > 0)]
        if train["week"].nunique() < MIN_TRAIN_WEEKS:
            continue
        test = p.index[(p["week"] == w) & p["eligible"]]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            if kind == "ranker":
                train = train.sort_values("week", kind="stable")
                label = train.groupby("week")["next_excess"].transform(
                    lambda v: pd.qcut(v.rank(method="first"), 5, labels=False)).astype(int)
                m = _lgbm(kind)
                m.fit(X.loc[train.index], label, group=train.groupby("week", sort=True).size().to_numpy())
                out.loc[test] = m.predict(X.loc[test])
            elif kind.startswith("eff_"):
                y = train["next_excess"] / train["next_n"]
                if kind == "eff_ridge":
                    m = _ridge()
                    m.fit(X.loc[train.index], y, ridge__sample_weight=train["n1"])
                else:
                    m = _lgbm("lgbm")
                    m.fit(X.loc[train.index], y, sample_weight=train["n1"])
                out.loc[test] = m.predict(X.loc[test]) * p.loc[test, "n1"]
            else:
                m = _ridge() if kind == "ridge" else _lgbm(kind)
                m.fit(X.loc[train.index], train["next_excess"])
                out.loc[test] = m.predict(X.loc[test])
    return out


RULES = ["ewm_excess_h1", "ewm_excess_h2", "ewm_excess_h4", "past_target_ewm",
         "shrink_to_city", "blend_a0.5", "blend_a1", "blend_a2"]
MODELS = ["ridge", "lgbm", "lgbm_huber", "eff_ridge", "eff_lgbm", "ranker"]
METHODS = RULES + MODELS


def score_table(p: pd.DataFrame) -> pd.DataFrame:
    """Rules:
    ewm_excess_h{1,2,4}  exponentially weighted average of the zone's weekly excess (half-life in weeks)
    past_target_ewm      average of the zone's realised outcomes so far
    shrink_to_city       volume x (zone effect shrunk toward the city-wide effect, empirical Bayes)
    blend_a{a}           last week's excess + a x volume x city-wide effect"""
    s = pd.DataFrame(index=p.index)
    s["highest_volume"] = p["n1"]
    s["last_week_excess"] = p["excess_late"]
    for m in ("ewm_excess_h1", "ewm_excess_h2", "ewm_excess_h4", "past_target_ewm"):
        s[m] = p[m]
    s["shrink_to_city"] = p["n1"] * (p["eb_weight"] * p["eff"] + (1 - p["eb_weight"]) * p["city_eff"])
    for a in (0.5, 1, 2):
        s[f"blend_a{a}"] = p["excess_late"] + a * p["n1"] * p["city_eff"]
    for kind in MODELS:
        s[kind] = model_scores(p, kind)
    # where a model has too little history yet, it falls back to last week's excess
    for m in METHODS:
        s[m] = s[m].fillna(s["last_week_excess"])
    return s


def replay(p: pd.DataFrame, s: pd.DataFrame, capacities=C.CAPACITIES) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows, picks = [], []
    scored = p.loc[p["next_excess"].notna(), "week"].unique()
    for w, c in p[p["week"].isin(scored)].groupby("week"):
        pos = c.set_index("zone")["next_excess"].clip(lower=0).fillna(0)
        e = c[c["eligible"]]
        elig_pos = pos.reindex(e["zone"]).sort_values(ascending=False)
        for k in capacities:
            oracle = float(elig_pos.head(k).sum())
            for m in [*BASELINES, *METHODS, "oracle"]:
                if m == "oracle":
                    zs = elig_pos.head(k).index.tolist()
                else:
                    t = pd.DataFrame({"zone": e["zone"].to_numpy(), "score": s.loc[e.index, m].to_numpy()})
                    t = t.dropna().sort_values(["score", "zone"], ascending=[False, True])
                    zs = t["zone"].head(k).astype(int).tolist()
                got = float(pos.reindex(zs).fillna(0).sum())
                rows.append({"week": w, "k": k, "method": m, "captured": got, "oracle": oracle,
                             "capture": got / oracle if oracle > 0 else np.nan})
                if k == C.REVIEWS_PER_WEEK:
                    picks += [{"week": w, "method": m, "rank": i, "zone": z} for i, z in enumerate(zs, 1)]
    return pd.DataFrame(rows), pd.DataFrame(picks)


def _summary(metrics: pd.DataFrame, ws: list, k: int = C.REVIEWS_PER_WEEK) -> pd.DataFrame:
    m = metrics[(metrics["k"] == k) & metrics["week"].isin(ws)]
    out = m.groupby("method").agg(captured=("captured", "sum"), oracle=("oracle", "sum")).reset_index()
    out["capture"] = out["captured"] / out["oracle"]
    return out.sort_values("captured", ascending=False).reset_index(drop=True)


def importance(p: pd.DataFrame) -> list[dict]:
    """Gain importance of the gradient-boosted model fitted on all development rows (descriptive only)."""
    dev_rows = p[p["eligible"] & p["next_excess"].notna()]
    m = _lgbm("lgbm")
    m.fit(dev_rows[FEATURES].astype(float), dev_rows["next_excess"])
    gain = m.booster_.feature_importance(importance_type="gain")
    imp = pd.DataFrame({"feature": FEATURES, "gain_share": gain / gain.sum()})
    return imp.sort_values("gain_share", ascending=False).to_dict("records")


def choose(metrics: pd.DataFrame, dev: list) -> str:
    """The method carried forward: most excess captured at the Monday capacity on development weeks."""
    return _summary(metrics, dev).set_index("method").loc[METHODS, "captured"].idxmax()


def evaluate(cells: pd.DataFrame, cand: pd.DataFrame, out_dir: Path | None = None) -> dict:
    p = panel(cells, cand)
    s = score_table(p)
    metrics, picks = replay(p, s)
    dev, hold = split(metrics)
    k = C.REVIEWS_PER_WEEK
    dev_sum, hold_sum = _summary(metrics, dev), _summary(metrics, hold)
    d = dev_sum.set_index("method")
    chosen = choose(metrics, dev)
    h = hold_sum.set_index("method")
    strongest = h.loc[BASELINES, "captured"].idxmax()
    res = {
        "weeks": {"dev": [str(pd.Timestamp(dev[0]).date()), str(pd.Timestamp(dev[-1]).date())],
                  "holdout": [str(pd.Timestamp(hold[0]).date()), str(pd.Timestamp(hold[-1]).date())]},
        "holdout_seen_before_round": True,
        "methods": METHODS, "methods_searched": len(METHODS),
        "chosen_on_dev": chosen,
        "dev_ratio_chosen_vs_last_week_excess": float(d.loc[chosen, "captured"] / d.loc["last_week_excess", "captured"]),
        "dev_ratio_chosen_vs_highest_volume": float(d.loc[chosen, "captured"] / d.loc["highest_volume", "captured"]),
        "strongest_baseline_on_holdout": strongest,
        "holdout_ratio_chosen_vs_strongest": float(h.loc[chosen, "captured"] / h.loc[strongest, "captured"]),
        "holdout_ceiling_vs_strongest": float(h.loc["oracle", "captured"] / h.loc[strongest, "captured"]),
        "holdout_capture_chosen": float(h.loc[chosen, "capture"]),
        "holdout_capture_strongest": float(h.loc[strongest, "capture"]),
        "holdout_capture_last_week_excess": float(h.loc["last_week_excess", "capture"]),
        "holdout_by_capacity": {kk: _summary(metrics, hold, kk).to_dict("records") for kk in C.CAPACITIES},
        "bootstrap_vs_strongest": paired_bootstrap(metrics, hold, chosen, strongest, k),
        "bootstrap_vs_last_week_excess": paired_bootstrap(metrics, hold, chosen, "last_week_excess", k),
        "dev": dev_sum.to_dict("records"), "holdout": hold_sum.to_dict("records"),
        "importance": importance(p[p["week"].isin(dev)]),
    }
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        metrics.to_parquet(out_dir / "forecast_weeks.parquet", index=False)
        picks.to_parquet(out_dir / "forecast_picks.parquet", index=False)
        (out_dir / "forecast.json").write_text(json.dumps(res, indent=2, default=str))
    return res

"""Run every analysis experiment and write machine-readable results.

    python -m dispatch_review.analytics.experiments --out reports/results [--seeds 5]

Chronology: warm-up (baselines fill) -> train -> validation -> test. Models are fitted on
train, tuned with early stopping / threshold choice on validation, and the test window is
scored once with the choices fixed. All randomness is seeded.
"""
from __future__ import annotations

import argparse
import json
import time
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np
import pandas as pd

from .. import config as cfg
from . import features as feats
from . import inject, methods, models, panel
from .detector import CELL, DetectorParams, detect, score, top_n

Z_GRID = (2.0, 2.5, 3.0, 3.5, 4.0, 5.0)


def _boot_ci(values_by_date: pd.DataFrame, stat, n_boot: int = 1000, seed: int = 0) -> list[float]:
    """Percentile CI from resampling whole dates (keeps within-day dependence)."""
    rng = np.random.default_rng(seed)
    dates = values_by_date["request_date"].unique()
    groups = {d: g for d, g in values_by_date.groupby("request_date")}
    out = []
    for _ in range(n_boot):
        pick = rng.choice(dates, size=len(dates), replace=True)
        out.append(stat(pd.concat([groups[d] for d in pick])))
    return [float(np.nanpercentile(out, 2.5)), float(np.nanpercentile(out, 97.5))]


def _hits(plan_df: pd.DataFrame, top: pd.DataFrame) -> pd.Series:
    m = plan_df.merge(top[CELL + ["rank"]], on=CELL, how="left")
    return m["rank"].notna()


def injection_eval(k, frame_fn, window_dates, start, seeds, params, ctx_fn, top=5):
    """Return per-case rows (one per planted case per method per seed)."""
    rows = []
    for seed in seeds:
        cells_inj, plan = inject.run(k, window_dates, start=None, seed=seed, params=params)
        frame = frame_fn(cells_inj)
        ranked = methods.rank(cells_inj, top=top, params=params, start=start, frame=frame, **ctx_fn())
        for name, t in ranked.items():
            for kind, pdf in (("problem", plan.positives), ("decoy", plan.decoys)):
                pdf = pdf.copy()
                pdf["found"] = _hits(pdf, t).to_numpy()
                pdf["method"], pdf["kind"], pdf["seed"] = name, kind, seed
                rows.append(pdf)
        # attach the realised size of each planted case for error analysis
        info = cells_inj.merge(plan.positives, on=CELL)[CELL + ["n_valid_wait", "effect_se_min", "wait_mean_min"]]
        rows.append(info.assign(method="_case_info", kind="problem", seed=seed))
        dinfo = cells_inj.merge(plan.decoys, on=CELL)[CELL + ["mix_effect_min", "excess_wait_min", "performance_effect_min"]]
        rows.append(dinfo.assign(method="_case_info", kind="decoy", seed=seed))
    return pd.concat(rows, ignore_index=True)


def summarise_injection(df: pd.DataFrame, n_boot: int) -> list[dict]:
    out = []
    res = df[df["method"] != "_case_info"]
    for name, g in res.groupby("method", sort=False):
        p, d = g[g["kind"] == "problem"], g[g["kind"] == "decoy"]
        row = {"method": name, "problem_recall_at_5": float(p["found"].mean()),
               "decoy_rate_at_5": float(d["found"].mean()),
               "recall_by_delta": {str(k): float(v) for k, v in p.groupby("delta_min")["found"].mean().items()}}
        if n_boot:
            row["problem_recall_ci95"] = _boot_ci(p, lambda x: x["found"].mean(), n_boot)
            row["decoy_rate_ci95"] = _boot_ci(d, lambda x: x["found"].mean(), n_boot)
        out.append(row)
    return out


def fdr_table(cells: pd.DataFrame, params: DetectorParams) -> list[dict]:
    """Empirical false-discovery estimate from the symmetric (negative) side of the z
    distribution on real, un-injected cells: under no real change z is symmetric, so cells
    that look equally 'improved' estimate how many flags are noise."""
    el = cells[cells["eligible"]]
    days = el["request_date"].nunique()
    rows = []
    for t in Z_GRID:
        pos = ((el["performance_effect_min"] >= params.flag_min_excess_minutes) & (el["performance_z"] >= t)).sum()
        neg = ((el["performance_effect_min"] <= -params.flag_min_excess_minutes) & (el["performance_z"] <= -t)).sum()
        rows.append({"z_threshold": t, "flags_per_day": pos / days, "mirror_per_day": neg / days,
                     "estimated_fdr": float(neg / pos) if pos else None})
    return rows


def _top(k, params, start):
    sc = score(detect(k, params), params)
    return top_n(sc[sc["request_date"] >= start])


def jaccard_by_day(a: pd.DataFrame, b: pd.DataFrame) -> float:
    ka = a.groupby("request_date").apply(lambda g: set(zip(g.location_id, g.daypart)), include_groups=False)
    kb = b.groupby("request_date").apply(lambda g: set(zip(g.location_id, g.daypart)), include_groups=False)
    days = ka.index.union(kb.index)
    vals = []
    for d in days:
        x, y = ka.get(d, set()), kb.get(d, set())
        vals.append(1.0 if not (x | y) else len(x & y) / len(x | y))
    return float(np.mean(vals))


def scenarios(cells: pd.DataFrame, lists: dict[str, pd.DataFrame], n_boot: int) -> dict:
    """What would fixing the listed problems be worth? Measured in rider-minutes of
    performance-driven excess wait (positive performance effect x trips). Not causal: it is the
    ceiling if the listed problems were fully or partly resolved on the day."""
    el = cells[cells["eligible"]].copy()
    el["excess_rm"] = el["performance_effect_min"].clip(lower=0).fillna(0) * el["n_valid_wait"]
    days = el["request_date"].nunique()
    total = el["excess_rm"].sum()
    flagged = el.loc[el["is_flagged"], "excess_rm"].sum()
    out = {"days": int(days), "total_excess_rider_minutes_per_day": total / days,
           "flagged_share_of_excess": float(flagged / total) if total else None, "lists": {}}
    for name, t in lists.items():
        m = t[CELL].merge(el[CELL + ["excess_rm", "n_valid_wait"]], on=CELL, how="left").fillna({"excess_rm": 0})
        per_day = m.groupby("request_date")["excess_rm"].sum().reindex(el["request_date"].unique(), fill_value=0)
        items = len(m)
        entry = {"items_per_day": items / days, "excess_rider_minutes_per_day": float(per_day.mean()),
                 "share_of_all_excess": float(per_day.sum() / total) if total else None,
                 "excess_rider_minutes_per_item": float(m["excess_rm"].sum() / items) if items else 0.0,
                 "resolve_25pct_rider_hours_per_30d": float(per_day.mean() * 0.25 * 30 / 60),
                 "resolve_50pct_rider_hours_per_30d": float(per_day.mean() * 0.50 * 30 / 60),
                 "resolve_100pct_rider_hours_per_30d": float(per_day.mean() * 30 / 60)}
        if n_boot:
            pdf = per_day.rename("v").reset_index().rename(columns={"index": "request_date"})
            entry["excess_rider_minutes_per_day_ci95"] = _boot_ci(pdf, lambda x: x["v"].mean(), n_boot)
        out["lists"][name] = entry
    return out


def run(out_dir: Path, warmup_weeks=4, val_weeks=8, test_weeks=8, seeds=5, n_boot=1000,
        params: DetectorParams = DetectorParams(), synthetic: bool = False) -> dict:
    t0 = time.time()
    out_dir.mkdir(parents=True, exist_ok=True)
    con = panel.connect()
    k = panel.components(con)
    ctx = panel.cell_context(con)
    split = models.make_split(pd.Series(k["request_date"].unique()), warmup_weeks, val_weeks, test_weeks)
    cells = detect(k, params)
    frame = feats.build(cells, ctx)
    result = {"synthetic": synthetic, "params": asdict(params), "split": split.as_dict()}

    # A. expected-wait models
    comp = models.compare(frame, split)
    mdl = comp.pop("_models")
    elig = frame[frame["eligible"] & frame["wait_mean_min"].notna()]
    sigma2 = models.residual_scale(mdl["lightgbm"], split.window(elig, "validation"))
    iforest = methods.fit_iforest(split.window(elig, "train"))
    comp["lightgbm_residual_sigma_min"] = float(np.sqrt(sigma2))
    result["expected_wait_models"] = comp

    def ctx_fn():
        return {"model": mdl["lightgbm"], "sigma2": sigma2, "iforest": iforest}

    def frame_fn(c):
        return feats.build(c, ctx)

    # B. planted problems and decoys: validation (for choices) and test (reported)
    lookback = pd.Timedelta(weeks=max(params.baseline_weeks, 4) + 1)
    inj = {}
    for wname, lo, hi in (("validation", split.val_start, split.test_start - pd.Timedelta(days=1)),
                          ("test", split.test_start, split.end)):
        kw = k[(k["request_date"] >= lo - lookback) & (k["request_date"] <= hi)]
        dates = pd.date_range(lo, hi, freq="D")
        df = injection_eval(kw, frame_fn, dates, lo, range(seeds), params, ctx_fn)
        df.to_parquet(out_dir / f"injection_{wname}.parquet")
        inj[wname] = summarise_injection(df, n_boot if wname == "test" else 0)
        if wname == "test":
            pos = df[(df["method"] == methods.PRODUCTION) & (df["kind"] == "problem")]
            info = df[(df["method"] == "_case_info") & (df["kind"] == "problem")]
            ea = pos[CELL + ["seed", "delta_min", "found"]].merge(info[CELL + ["seed", "n_valid_wait", "effect_se_min"]], on=CELL + ["seed"])
            ea["volume_band"] = pd.qcut(ea["n_valid_wait"], 4, duplicates="drop").astype(str)
            ea["noise_band"] = pd.qcut(ea["effect_se_min"], 4, duplicates="drop").astype(str)
            result["error_analysis_production"] = {
                "recall_by_daypart": ea.groupby("daypart")["found"].mean().round(3).to_dict(),
                "recall_by_volume_band": ea.groupby("volume_band")["found"].mean().round(3).to_dict(),
                "recall_by_noise_band": ea.groupby("noise_band")["found"].mean().round(3).to_dict(),
                "recall_by_delta": ea.groupby("delta_min")["found"].mean().round(3).to_dict(),
            }
            dec = df[(df["method"] == methods.PRODUCTION) & (df["kind"] == "decoy")]
            dinfo = df[(df["method"] == "_case_info") & (df["kind"] == "decoy")]
            dd = dec[CELL + ["seed", "found"]].merge(dinfo[CELL + ["seed", "mix_effect_min", "performance_effect_min"]], on=CELL + ["seed"])
            result["decoy_realised_effects"] = {
                "mix_effect_min_median": float(dd["mix_effect_min"].median()),
                "performance_effect_min_median": float(dd["performance_effect_min"].median()),
                "flagged_decoys_median_performance_effect": float(dd.loc[dd["found"], "performance_effect_min"].median())
                if dd["found"].any() else None,
            }
    result["injection"] = inj

    # C. threshold choice: estimated false discoveries vs recall, chosen on validation
    val_cells, test_cells = split.window(cells, "validation"), split.window(cells, "test")
    result["fdr_validation"] = fdr_table(val_cells, params)
    result["fdr_test"] = fdr_table(test_cells, params)
    z_rows = []
    kv = k[(k["request_date"] >= split.val_start - lookback) & (k["request_date"] < split.test_start)]
    for t in Z_GRID:
        p = replace(params, flag_min_z=t)
        df = injection_eval(kv, frame_fn, pd.date_range(split.val_start, split.test_start - pd.Timedelta(days=1)),
                            split.val_start, range(min(seeds, 2)), p, lambda: {})
        prod = df[df["method"] == methods.PRODUCTION]
        z_rows.append({"z_threshold": t,
                       "problem_recall_at_5": float(prod.loc[prod["kind"] == "problem", "found"].mean()),
                       "decoy_rate_at_5": float(prod.loc[prod["kind"] == "decoy", "found"].mean())})
    result["z_threshold_validation"] = z_rows

    # D. sensitivity of the daily top 5 to every judgment call (test window, clean data)
    kt = k[(k["request_date"] >= split.test_start - lookback)]
    base_top = _top(kt, params, split.test_start)
    variants = {
        "baseline_weeks=2": replace(params, baseline_weeks=2), "baseline_weeks=6": replace(params, baseline_weeks=6),
        "baseline_weeks=8": replace(params, baseline_weeks=8),
        "min_trips=20": replace(params, min_trips=20), "min_trips=50": replace(params, min_trips=50),
        "min_trips=100": replace(params, min_trips=100),
        "flag_min_z=3": replace(params, flag_min_z=3.0), "flag_min_excess=0.5": replace(params, flag_min_excess_minutes=0.5),
        "flag_min_excess=2": replace(params, flag_min_excess_minutes=2.0),
        "max_valid_wait=60 (tail included)": replace(params, include_tail_to_60=True),
        "equal_weights": replace(params, weights={"severity": .25, "volume": .25, "persistence": .25, "confidence": .25}),
    }
    for comp_name in params.weights:
        w = dict(params.weights)
        w[comp_name] *= 1.5
        tot = sum(w.values())
        variants[f"{comp_name}_weight_x1.5"] = replace(params, weights={a: b / tot for a, b in w.items()})
    sens = []
    for name, p in variants.items():
        kt2 = k[(k["request_date"] >= split.test_start - pd.Timedelta(weeks=p.baseline_weeks + 1))]
        t2 = _top(kt2, p, split.test_start)
        sens.append({"variant": name, "jaccard_vs_production_top5": jaccard_by_day(base_top, t2),
                     "items_per_day": len(t2) / max(test_cells["request_date"].nunique(), 1)})
    result["sensitivity"] = sens

    # E. scenario analysis on the clean test window
    lists = methods.rank(cells, top=5, params=params, start=split.test_start, frame=frame, **ctx_fn())
    result["scenarios"] = scenarios(test_cells, lists, n_boot)
    result["runtime_s"] = round(time.time() - t0, 1)
    (out_dir / "experiments.json").write_text(json.dumps(result, indent=2, default=str))
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=cfg.REPO_ROOT / "reports" / "results")
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--boot", type=int, default=1000)
    ap.add_argument("--warmup-weeks", type=int, default=4)
    ap.add_argument("--val-weeks", type=int, default=8)
    ap.add_argument("--test-weeks", type=int, default=8)
    ap.add_argument("--synthetic", action="store_true", help="label outputs as synthetic (fixture runs)")
    a = ap.parse_args()
    r = run(a.out, a.warmup_weeks, a.val_weeks, a.test_weeks, a.seeds, a.boot, synthetic=a.synthetic)
    print(json.dumps({"runtime_s": r["runtime_s"], "split": r["split"]}, indent=2))


if __name__ == "__main__":
    main()

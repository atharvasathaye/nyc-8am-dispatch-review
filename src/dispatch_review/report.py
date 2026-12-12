"""Write reports/results.md from the machine-readable results, so every number in the
write-up comes from a file the analysis produced.

    python -m dispatch_review.report [--results reports/results] [--out reports/results.md]

Inputs (any may be missing; their sections are then marked "not run"):
  experiments.json   analytics.experiments
  explore.json       analytics.explore
  agent_eval.json    agent.evals
"""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

from dispatch_review import config as cfg

BANNER = ("> **Synthetic test data.** These numbers come from the generated test fixture, not from "
          "NYC trips. They show that the analysis runs end to end and must not be quoted as findings.")


def _load(d: Path, name: str):
    p = d / name
    return json.loads(p.read_text()) if p.exists() else None


def _f(x, d=2, pct=False):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "n/a"
    v = 100 * x if pct else x
    out = f"{v:,.{d}f}"
    if re.fullmatch(r"-0(\.0*)?", out):   # no "-0.00"
        out = out[1:]
    return out + ("%" if pct else "")


def _cell(col: str, v):
    """Format a value from explore.json by its column name."""
    if v is None:
        return "n/a"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, str):
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}T.*", v):
            return v[:7] if v[8:10] == "01" and col in ("month", "period") else v[:10]
        return v.replace("_", " ") if col in ("daypart", "primary_driver", "day_type") else v
    if "share" in col or "coverage" in col or col.endswith("_pct"):
        return _f(v, 2 if 0 < abs(v) < 0.01 else 1, pct=True)
    if col.endswith("per_day"):
        return _f(v, 0)
    if isinstance(v, float) and v.is_integer() and ("requests" in col or col == "rows" or col.startswith(("n_", "days", "flags", "cells"))):
        return f"{int(v):,}"
    if isinstance(v, int):
        return f"{v:,}"
    return _f(v)


HEAD = {"mean_wait_min": "Mean wait (min)", "long_wait_share": "Long-wait share", "requests": "Requests",
        "on_scene_coverage": "On-scene coverage", "dispatch_mean_min": "Dispatch (min)",
        "boarding_mean_min": "Boarding (min)", "zone_name": "Zone", "borough": "Borough", "daypart": "Daypart",
        "company_name": "Company", "primary_driver": "Likely driver", "flags": "Flags",
        "mean_performance_effect_min": "Mean performance effect (min)", "days_flagged": "Days flagged",
        "is_wav_request": "Wheelchair-accessible request", "is_airport": "Airport zone", "day_type": "Day type",
        "days": "Days", "requests_per_day": "Requests per day", "ntile_band": "Supply decile",
        "supply_ratio": "Dropoffs in previous hour per request", "cells": "Zone-daypart days",
        "license_num": "Licence", "rows": "Rows", "negative_wait_share": "Pickup before request",
        "over_max_wait_share": "Wait over 45 min", "duplicate_share": "Duplicates",
        "missing_on_scene_share": "No driver-arrival time", "valid_share": "Valid wait"}


def _table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return out


def _ci(v, pct=True):
    return f"{_f(v[0], 1, pct)} to {_f(v[1], 1, pct)}" if v else ""


def models_section(e: dict) -> list[str]:
    m = e["expected_wait_models"]
    test = m["windows"]["test"]
    floor = test["noise_floor_wmae_min"]
    rows = {r["model"]: r for r in test["models"]}
    base = rows.get("same_weekday_4wk (production baseline)")
    best = min(test["models"], key=lambda r: r["wmae_min"])
    lines = ["## Expected-wait models (test window)", "",
             f"Test window {m['split']['test_start']} to {m['split']['end']}, {m['n_cells']['test']:,} eligible cells. "
             "Metric: trip-weighted mean absolute error of each cell's mean wait (minutes). "
             f"Sampling-noise floor: {_f(floor, 3)} min.", ""]
    lines += _table(["Model", "MAE (min)", "vs production baseline", "Above noise floor (min)", "Coverage"],
                    [[r["model"], _f(r["wmae_min"], 3),
                      f"{base['wmae_min'] / r['wmae_min']:.2f}x" if base else "",
                      _f(r["wmae_min"] - floor, 3), _f(r.get("coverage"), 1, pct=True)]
                     for r in sorted(test["models"], key=lambda r: r["wmae_min"])])
    if base:
        ceiling = base["wmae_min"] / floor
        achieved = base["wmae_min"] / best["wmae_min"]
        reducible = base["wmae_min"] - floor
        closed = (base["wmae_min"] - best["wmae_min"]) / reducible if reducible > 0 else float("nan")
        if best["wmae_min"] <= floor * 1.02:
            reach = ("The best models are at the sampling-noise floor (within its estimation error): what is left "
                     "is the randomness of individual trips, which no expected value can remove.")
        else:
            reach = f"The best model closes {_f(closed, 0, pct=True)} of the gap between the baseline and the floor."
        lines += ["", "**5x stretch target.** Best model: "
                  f"{best['model']}, {achieved:.2f}x better than the production baseline. "
                  f"The floor puts the largest achievable factor at about {ceiling:.2f}x (baseline error / noise floor), "
                  + ("so 5x is not mathematically reachable on this data. " if ceiling < 5 else "so 5x is possible in principle. ")
                  + reach]
    if m.get("lightgbm_top_features"):
        top = ", ".join(f"{k} ({v:.2f})" for k, v in list(m["lightgbm_top_features"].items())[:6])
        lines += ["", f"LightGBM gain share, top features: {top}. Best iteration {m.get('lightgbm_best_iteration')}."]
    return lines


def detection_section(e: dict) -> list[str]:
    inj = e["injection"]["test"]
    lines = ["## Detection on planted problems and decoys (test window)", "",
             "Recall@5: share of planted slow-downs that appear in that day's top five. "
             "Decoy rate@5: share of planted mix-only decoys (more trips in slow components, no slower service) "
             "that appear in the top five. 95% intervals from resampling whole dates.", ""]
    rows = []
    for r in sorted(inj, key=lambda r: (-r["problem_recall_at_5"], r["decoy_rate_at_5"])):
        rows.append([r["method"], _f(r["problem_recall_at_5"], 1, pct=True), _ci(r.get("problem_recall_ci95")),
                     _f(r["decoy_rate_at_5"], 1, pct=True), _ci(r.get("decoy_rate_ci95"))])
    lines += _table(["Method", "Recall@5", "95% CI", "Decoy rate@5", "95% CI"], rows)
    by = {r["method"]: r for r in inj}
    if "highest_wait" in by and "priority_score (production)" in by:
        b, p = by["highest_wait"], by["priority_score (production)"]
        def factor(before, after):
            if before == after:
                return "no change"
            if after == 0:
                return "all removed"
            if before == 0:
                return "up from none"
            return f"{before / after:.1f}x fewer" if after < before else f"{after / before:.1f}x more"
        miss_b, miss_p = 1 - b["problem_recall_at_5"], 1 - p["problem_recall_at_5"]
        lines += ["", "Against the naive \"highest wait\" list: recall "
                  f"{_f(b['problem_recall_at_5'], 1, True)} -> {_f(p['problem_recall_at_5'], 1, True)} "
                  f"(missed problems: {factor(miss_b, miss_p)}), decoys "
                  f"{_f(b['decoy_rate_at_5'], 1, True)} -> {_f(p['decoy_rate_at_5'], 1, True)} "
                  f"({factor(b['decoy_rate_at_5'], p['decoy_rate_at_5'])}). "
                  "The 5x stretch target is checked on these two ratios."]
        best = max(inj, key=lambda r: (r["problem_recall_at_5"], -r["decoy_rate_at_5"]))
        if best["method"] != "priority_score (production)":
            lines += ["", f"The production score is not the best ranker of planted problems here: "
                      f"{best['method']} reaches {_f(best['problem_recall_at_5'], 1, True)} recall with "
                      f"{_f(best['decoy_rate_at_5'], 1, True)} decoys."]
    ea = e.get("error_analysis_production")
    if ea:
        lines += ["", "**Where the production list misses** (recall@5 by group):", ""]
        for key, label in [("recall_by_delta", "Planted delay (min)"), ("recall_by_daypart", "Daypart"),
                           ("recall_by_volume_band", "Valid trips in cell"), ("recall_by_noise_band", "Cell noise (SE, min)")]:
            if ea.get(key):
                lines.append(f"- {label}: " + ", ".join(f"{k}: {_f(v, 0, True)}" for k, v in ea[key].items()))
    dd = e.get("decoy_realised_effects")
    if dd:
        lines += ["", f"Planted decoys raised the cell average through mix (median mix effect {_f(dd['mix_effect_min_median'])} min) "
                  f"while the median performance effect was {_f(dd['performance_effect_min_median'])} min."]
    return lines


def threshold_section(e: dict) -> list[str]:
    lines = ["## Flag threshold", "",
             "Estimated false-discovery rate from the mirror image of the z distribution on un-planted cells "
             "(cells that got faster by as much as flagged cells got slower), and recall on the validation "
             "window, by z threshold. The mirror estimate assumes no citywide shift; where the city as a whole "
             "got faster or slower than its baseline, it is biased and can pass 100%.", ""]
    val = {r["z_threshold"]: r for r in e.get("z_threshold_validation", [])}
    fv = {r["z_threshold"]: r for r in e.get("fdr_validation", [])}

    def fdr(r):
        return "n/a" if r is None or r.get("estimated_fdr") is None else _f(r["estimated_fdr"], 0, True)
    rows = [[r["z_threshold"], _f(fv.get(r["z_threshold"], {}).get("flags_per_day"), 1),
             fdr(fv.get(r["z_threshold"])), _f(r["flags_per_day"], 1), fdr(r),
             _f(val.get(r["z_threshold"], {}).get("problem_recall_at_5"), 1, True),
             _f(val.get(r["z_threshold"], {}).get("decoy_rate_at_5"), 1, True)]
            for r in e.get("fdr_test", [])]
    lines += _table(["z >=", "Val. flags/day", "Val. est. FDR", "Test flags/day", "Test est. FDR",
                     "Val. recall@5", "Val. decoys@5"], rows)
    if any((r.get("estimated_fdr") or 0) > 1 for r in e.get("fdr_validation", []) + e.get("fdr_test", [])):
        lines += ["", "An estimate above 100% means more cells improved than worsened by that margin: the "
                  "citywide wait fell against its four-week baseline in that window, so the mirror is not "
                  "a usable null there."]
    return lines


def sensitivity_section(e: dict) -> list[str]:
    lines = ["## Sensitivity of the top five", "",
             "Average daily overlap (Jaccard) between the production top five and the list under each variant.", ""]
    lines += _table(["Variant", "Overlap with production", "Items per day"],
                    [[s["variant"], _f(s["jaccard_vs_production_top5"], 2), _f(s["items_per_day"], 1)]
                     for s in e.get("sensitivity", [])])
    return lines


def scenario_section(e: dict) -> list[str]:
    s = e.get("scenarios")
    if not s:
        return []
    lines = ["## Scenarios: what resolving the list is worth", "",
             f"Over {s['days']} test days the city had {_f(s['total_excess_rider_minutes_per_day'], 0)} rider-minutes a day "
             "of performance-driven excess wait. Ceilings, not forecasts (see methodology section 9).", ""]
    rows = [[name, _f(v["items_per_day"], 1), _f(v["excess_rider_minutes_per_day"], 0),
             _ci(v.get("excess_rider_minutes_per_day_ci95"), pct=False), _f(v["share_of_all_excess"], 1, True),
             _f(v["resolve_25pct_rider_hours_per_30d"], 0), _f(v["resolve_50pct_rider_hours_per_30d"], 0)]
            for name, v in sorted(s["lists"].items(), key=lambda kv: -kv[1]["excess_rider_minutes_per_day"])]
    lines += _table(["List", "Items/day", "Excess rider-min/day", "95% CI", "Share of city excess",
                     "Rider-hours/30d at 25%", "at 50%"], rows)
    li = s["lists"]
    if "highest_wait" in li and "priority_score (production)" in li and li["highest_wait"]["excess_rider_minutes_per_day"]:
        ratio = li["priority_score (production)"]["excess_rider_minutes_per_day"] / li["highest_wait"]["excess_rider_minutes_per_day"]
        lines += ["", f"The production list covers {ratio:.1f}x the excess rider-minutes of the naive highest-wait list."]
    return lines


def explore_section(x: dict) -> list[str]:
    lines = ["## What the data shows", ""]
    if x.get("monthly"):
        lines += ["**By month**", ""]
        lines += _table(["Month", "Requests", "Valid waits", "Mean wait (min)", "Long-wait share"],
                        [[_cell("month", r["month"]), _cell("requests", r["requests"]), _f(r["valid_share"], 1, True),
                          _f(r["mean_wait_min"]), _f(r["long_wait_share"], 1, True)] for r in x["monthly"]])
    if x.get("city_decomposition_monthly"):
        lines += ["", "**Change in the citywide mean wait vs the first month, split into mix and performance**", ""]
        lines += _table(["Period", "Mean wait", "Change", "Mix", "Performance"],
                        [[_cell("period", r["period"]), _f(r["mean_wait_min"]), _f(r["change_vs_first_min"]), _f(r["mix_effect_min"]),
                          _f(r["performance_effect_min"])] for r in x["city_decomposition_monthly"]])
    for key, title, cols in [
        ("daypart", "By daypart", ["daypart", "requests", "mean_wait_min", "long_wait_share"]),
        ("borough", "By borough", ["borough", "requests", "mean_wait_min", "long_wait_share"]),
        ("company", "By company", ["company_name", "requests", "mean_wait_min", "on_scene_coverage", "dispatch_mean_min",
                                   "boarding_mean_min"]),
        ("worst_zones", "Slowest zones (enough trips)", ["zone_name", "borough", "requests", "mean_wait_min"]),
        ("flag_drivers", "Flags by likely driver", ["primary_driver", "flags", "mean_performance_effect_min"]),
        ("chronic_cells", "Most often flagged zone-dayparts", ["zone_name", "daypart", "days_flagged",
                                                              "mean_performance_effect_min"]),
        ("wav", "Wheelchair-accessible requests", ["is_wav_request", "requests", "mean_wait_min", "long_wait_share"]),
        ("airport", "Airport zones", ["is_airport", "requests", "mean_wait_min"]),
        ("holiday", "Weekdays vs weekends and holidays", ["day_type", "days", "requests_per_day", "mean_wait_min"]),
        ("supply_vs_wait", "Wait by supply proxy decile (zone-daypart days with 30+ trips)",
         ["ntile_band", "supply_ratio", "mean_wait_min", "cells"]),
        ("dq_by_company", "Data quality by licence (share of rows)",
         ["license_num", "rows", "negative_wait_share", "over_max_wait_share", "duplicate_share",
          "missing_on_scene_share", "valid_share"]),
    ]:
        if x.get(key):
            lines += ["", f"**{title}**", ""]
            lines += _table([HEAD.get(c, c) for c in cols], [[_cell(c, r.get(c)) for c in cols] for r in x[key]])
    w = (x.get("weather_matched") or [None])[0]
    if w:
        lines += ["", f"Wet vs dry hours in the same zone, daypart and weekday: wait difference {_f(w['wet_minus_dry_wait_min'])} min, "
                  f"demand change {_f(w['wet_demand_change_pct'], 1, True)} ({w['matched_cells']:,} matched cells)."]
    return lines


def agent_section(a: dict) -> list[str]:
    s = a.get("summary", a)
    lines = ["## AI agent evaluation", "",
             f"Provider: {s.get('provider', 'offline')}. {s.get('n_cases', len(a.get('cases', [])))} cases.", ""]
    keys = [("pass_rate", "Pass rate", True), ("numerical_accuracy", "Numerical accuracy", True),
            ("refusal_accuracy", "Refusal accuracy", True), ("sql_block_rate", "Hostile SQL blocked", True),
            ("shown_answers_with_unsupported_claims", "Shown answers with unsupported claims", False),
            ("drafts_with_unsupported_claims", "Drafts with unsupported claims (before the check)", False),
            ("withheld", "Answers withheld by the check", False)]
    rows = []
    for k, label, pct in keys:
        if k in s:
            rows.append([label, _f(s[k], 1, True) if pct else s[k]])
    vm = s.get("verifier_mutations")
    if isinstance(vm, dict):
        rows.append(["Planted errors caught by the verifier", f"{vm.get('detected')} of {vm.get('n')}"])
    lines += _table(["Measure", "Value"], rows)
    if s.get("by_category"):
        lines += ["", "By category: " + ", ".join(f"{k} {v.get('passed', '?')}/{v.get('n', '?')}" if isinstance(v, dict)
                                                  else f"{k} {v}" for k, v in s["by_category"].items())]
    return lines


def build(results_dir: Path) -> str:
    e = _load(results_dir, "experiments.json")
    x = _load(results_dir, "explore.json")
    a = _load(results_dir, "agent_eval.json")
    synthetic = bool((e or {}).get("synthetic")) or bool((x or {}).get("synthetic"))
    lines = ["# Results", "", "Generated by `python -m dispatch_review.report` from the files in "
             f"`{results_dir.name}/`. Do not edit by hand.", ""]
    if synthetic:
        lines += [BANNER, ""]
    if e:
        sp = e["split"]
        lines += [f"Chronological split: train from {sp['train_start']}, validation from {sp['val_start']}, "
                  f"test {sp['test_start']} to {sp['end']}. Runtime {e.get('runtime_s')} s.", ""]
    for part, fn, src in [(x, explore_section, "explore.json"), (e, detection_section, "experiments.json"),
                          (e, threshold_section, "experiments.json"), (e, models_section, "experiments.json"),
                          (e, sensitivity_section, "experiments.json"), (e, scenario_section, "experiments.json"),
                          (a, agent_section, "agent_eval.json")]:
        if part:
            lines += fn(part) + [""]
        else:
            lines += [f"_{src} not found: section not run._", ""]
    return "\n".join(lines)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", type=Path, default=cfg.REPO_ROOT / "reports" / "results")
    ap.add_argument("--out", type=Path, default=None)
    a = ap.parse_args(argv)
    out = a.out or a.results.parent / "results.md"
    out.write_text(build(a.results))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()

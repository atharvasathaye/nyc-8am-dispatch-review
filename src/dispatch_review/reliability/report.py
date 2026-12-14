"""Write reports/reliability.md and reports/ops-brief.html from the saved results only.
Every number in them comes from reliability.json or the parquet tables beside it.

    python -m dispatch_review.reliability.report [--results DIR] [--out DIR]
"""
from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from pathlib import Path

import pandas as pd

from .. import config as cfg
from . import challenge
from . import contract as C
from .brief import render_brief


def pp(x, d=1):
    return "n/a" if x is None else f"{100 * x:+.{d}f} pts"


def pct(x, d=1):
    return "n/a" if x is None else f"{100 * x:.{d}f}%"


def n(x):
    return f"{int(x):,}"


def table(rows: list[dict], cols: list[tuple[str, str, Callable]]) -> str:
    head = "| " + " | ".join(c[0] for c in cols) + " |\n|" + "---|" * len(cols) + "\n"
    return head + "".join("| " + " | ".join(f(r[k]) if r.get(k) is not None else "n/a" for _, k, f in cols) + " |\n"
                          for r in rows)


def forecast_section(fc: dict | None) -> list[str]:
    if not fc:
        return []
    b, bl = fc["bootstrap_vs_strongest"], fc["bootstrap_vs_last_week_excess"]
    return [
        "\n## Second round: forecasting rankings\n",
        f"{fc['methods_searched']} rankings that forecast next week's extra late rides from each zone's history "
        "(smoothed past excess, shrinkage toward the city-wide trend, blends of last week's excess with that trend, "
        "and walk-forward ridge, LightGBM and LightGBM ranking models refitted each week on earlier weeks only). "
        "The one carried forward was chosen on development weeks only. The round-one holdout results had been seen "
        "before this round was built, so the holdout is no longer blind for it.\n",
        f"- Chosen on development weeks: {fc['chosen_on_dev']}, {fc['dev_ratio_chosen_vs_last_week_excess']:.2f}x last week's "
        f"excess and {fc['dev_ratio_chosen_vs_highest_volume']:.2f}x highest volume there.",
        f"- Holdout: {fc['holdout_ratio_chosen_vs_strongest']:.2f}x the strongest simple ranking ({fc['strongest_baseline_on_holdout']}; "
        f"paired 90% interval {b['ratio_ci90'][0]:.2f} to {b['ratio_ci90'][1]:.2f}) and {bl['ratio']:.2f}x last week's excess "
        f"(interval {bl['ratio_ci90'][0]:.2f} to {bl['ratio_ci90'][1]:.2f}). The gain on development weeks did not hold.",
        f"- Ceiling for comparison: the best possible five captured {fc['holdout_ceiling_vs_strongest']:.2f}x the strongest "
        "simple ranking on the holdout.\n",
        table(fc["holdout"], [("Method", "method", str), ("Excess captured", "captured", lambda x: f"{x:,.0f}"),
                              ("Share of best possible", "capture", pct)]),
        "\nThe holdout rows other than the chosen method are shown for completeness; picking from them now would be "
        "choosing on the holdout.\n"]


def build(R: dict, results: Path) -> str:
    cov, rep = R["coverage"], R["replay"]
    t = R["reconciliation_total"]
    cw = pd.DataFrame(R["city_weeks"])
    alerts = cw[cw["raw_change"] >= 0.02]
    ch = rep["chosen_on_dev"]["challenger"]
    strongest = rep["strongest_credible_baseline_on_holdout"]
    b = rep["bootstrap_vs_strongest"]
    z = R["challenge_zone_weeks"]
    d = R["challenge_city_days"]
    out = ["# Late pickups: was it the places and hours, or the ride mix?\n",
           f"Generated from `{results.name}/reliability.json` by `python -m dispatch_review.reliability.report`. "
           "Late = more than 600 seconds from request to pickup (600 s exactly is on time). Ten minutes and five "
           "reviews a week are hypothetical operating rules for this exercise, not any company's policy.\n",
           "## Coverage\n",
           f"- Pickup weeks {cov['first_pickup_week']} to {cov['last_pickup_week']} ({cov['complete_weeks']} complete "
           f"Monday to Sunday weeks, {cov['days']} days), from the file months {', '.join(cov['file_months'])}.",
           f"- {n(t['raw_records'])} raw records; {n(t['included'])} included ({pct(t['included'] / t['raw_records'], 2)}).\n",
           "## Every record accounted for\n",
           "Each record gets exactly one primary reason, checked in this order.\n",
           table([{"reason": k.replace('_', ' '), "rows": t[k], "share": t[k] / t["raw_records"]} for k in
                  ["duplicate", "missing_pickup", "missing_request", "unknown_zone", "dst_ambiguous", "negative_wait", "included"]],
                 [("Reason", "reason", str), ("Records", "rows", n), ("Share", "share", lambda x: pct(x, 3))]),
           "\n## City level: rises in the late share, split into mix and like-for-like\n",
           f"Weeks compared with the 8 weeks before. {len(alerts)} of {len(cw)} weeks rose by 2 points or more.\n"]
    if len(alerts):
        out.append(table(alerts.sort_values("raw_change", ascending=False).head(8).to_dict("records"),
                         [("Week", "week", str), ("Raw change", "raw_change", pp), ("Ride mix", "mix", pp),
                          ("Like-for-like", "within", pp), ("Unmatched cells", "residual", pp),
                          ("Baseline-weighted", "within_std", pp)]))
    out += ["\n## Challenge this alert: the search for reversals\n",
            f"Rules fixed before the search: an alert is a zone-week whose raw late share rose {challenge.ALERT_MIN_RISE_PP:.0f}+ "
            f"points against its own 8 prior weeks, with at least {C.SUPPORT[0]} rides that week and {C.SUPPORT[1]} in the "
            "8 baseline weeks. A reversal "
            "means the like-for-like change is zero or negative; an attenuation means it is less than half the raw change.\n",
            f"- Zone-weeks searched: {n(z['alerts_searched'])} alerts among {n(z['eligible_zone_weeks'])} eligible zone-weeks. "
            f"Outcomes: {', '.join(f'{k} {v}' for k, v in z['counts'].items())}.",
            f"- City days searched: {n(d['alert_days'])} alert days among {n(d['days_searched'])} days, each against its 8 prior "
            f"same weekdays. Outcomes: {', '.join(f'{k} {v}' for k, v in d['counts'].items())}.\n"]
    if z["strongest_reversal"]:
        r = z["strongest_reversal"][0]
        out.append(f"Strongest reversal (exploratory, picked from {n(z['alerts_searched'])} alerts): {r['zone_name']}, "
                   f"week of {r['week']}: raw {pp(r['raw_change'])}, ride mix {pp(r['mix'])}, like-for-like {pp(r['within'])}.\n")
    elif z["strongest_attenuation"]:
        r = z["strongest_attenuation"][0]
        out.append(f"No reversal. Strongest attenuation (exploratory): {r['zone_name']}, week of {r['week']}: raw "
                   f"{pp(r['raw_change'])}, like-for-like {pp(r['within'])}.\n")
    else:
        out.append("No alert reversed or attenuated. The app's synthetic teaching case shows what a reversal looks like.\n")
    out += ["## Sensitivity\n",
            table(R["sensitivity"], [("Variant", "variant", str), ("Rides", "rides", n), ("Late share", "late_share", lambda x: pct(x, 2)),
                                     ("Like-for-like correlation with primary", "within_corr_with_primary", lambda x: f"{x:.3f}"),
                                     ("Top-5 overlap with primary", "top5_overlap_with_primary", lambda x: pct(x, 1))]),
            "\n## Checks on the decomposition\n",
            f"- An independent SQL implementation matches the Python one on {n(R['sql_cross_check']['rows_compared'])} zone-weeks "
            f"(largest difference in the like-for-like term: {R['sql_cross_check']['max_abs_diff_within']:.1e}).",
            "- Support rules, share of rides and of positive excess they keep:\n",
            table(R["support_coverage"], [("Support (week/baseline rides)", "support", str), ("Eligible zone-weeks", "eligible_zone_weeks", n),
                                          ("Share of rides", "share_of_rides", pct), ("Share of positive excess", "share_of_positive_excess", pct)])]
    if R.get("histogram_error"):
        out += ["\n- Percentiles from the binned histogram against exact values on random trip samples:\n",
                table([{"sample": k, **v} for k, v in R["histogram_error"].items()],
                      [("Sample", "sample", str), ("Rides", "rides", n), ("p50 error (min)", "abs_error_p50_min", lambda x: f"{x:.2f}"),
                       ("p90 error (min)", "abs_error_p90_min", lambda x: f"{x:.2f}")])]
    out += ["\n## Replay: the Monday five, week by week\n",
            f"{rep['weeks']['decision_weeks']} decision weeks. Development {rep['weeks']['dev'][0]} to {rep['weeks']['dev'][1]}; "
            f"locked holdout {rep['weeks']['holdout'][0]} to {rep['weeks']['holdout'][1]} (final {C.HOLDOUT_WEEKS} weeks). Outcome: "
            "next week's late pickups above each cell's rate frozen at decision time, summed over the five zones picked.\n",
            f"- Ceiling first: on the holdout, the best possible five captured {rep['ceiling']['holdout_oracle_over_strongest_baseline']:.2f}x "
            f"what the strongest simple ranking ({strongest}) captured, so a 5x gain was {'possible' if rep['ceiling']['holdout_oracle_over_strongest_baseline'] >= 5 else 'not possible'} on this data.",
            f"- Chosen on development weeks: {ch}; frozen baseline {rep['chosen_on_dev']['frozen_baseline']}.",
            f"- Holdout: the chosen ranking captured {rep['holdout_ratio_challenger_vs_strongest']:.2f}x the strongest simple ranking "
            f"(paired 90% interval of the ratio {b['ratio_ci90'][0]:.2f} to {b['ratio_ci90'][1]:.2f}; better in {b['weeks_a_better']} weeks, "
            f"worse in {b['weeks_b_better']}).\n",
            table(sorted(rep["holdout"], key=lambda r: -r["captured"]),
                  [("Method", "method", str), ("Excess captured", "captured", lambda x: f"{x:,.0f}"), ("Share of best possible", "capture", pct),
                   ("Share of positive excess covered", "covered", pct), ("Precision@5", "precision", pct), ("Wasted picks", "wasted", n),
                   ("Unused slots", "unused", n), ("Turnover", "turnover", pct)]),
            *forecast_section(R.get("forecast")),
            "\n## Limitations\n",
            "- Trip records hold completed trips only: no cancelled or unfulfilled requests, no driver supply, no cause.",
            "- Pickup weeks are assigned by pickup time; a trip requested late Sunday and picked up Monday counts in Monday's week.",
            "- The zone-week reversal search is exploratory: the strongest of many comparisons will look stronger than it is.",
            "- The replay counts late pickups above a frozen reference; it cannot show what an investigation would have fixed.\n"]
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="dispatch_review.reliability.report")
    ap.add_argument("--results", type=Path, default=cfg.REPO_ROOT / "reports" / "results" / "reliability")
    ap.add_argument("--out", type=Path, default=cfg.REPO_ROOT / "reports")
    a = ap.parse_args(argv)
    R = json.loads((a.results / "reliability.json").read_text())
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "reliability.md").write_text(build(R, a.results))
    html = render_brief(R, pd.read_parquet(a.results / "weekly_candidates.parquet"),
                        pd.read_parquet(a.results / "replay_picks.parquet"))
    (a.out / "ops-brief.html").write_text(html)
    print(f"wrote {a.out / 'reliability.md'} and {a.out / 'ops-brief.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

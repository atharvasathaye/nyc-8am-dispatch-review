"""Write docs/claims.md: every number the README, case study, resume and interview notes use,
read from the published results with the JSON path it came from. Prose that quotes a number must
quote it from here; tests/test_claims.py checks the README against this file.

    python scripts/claims_ledger.py --results reports/results/reliability --out docs/claims.md
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def claims(r: dict) -> list[tuple[str, str, str]]:
    rec, rep = r["reconciliation_total"], r["replay"]
    z, d = r["challenge_zone_weeks"], r["challenge_city_days"]
    hold = {x["method"]: x for x in rep["holdout"]}
    strong = rep["strongest_credible_baseline_on_holdout"]
    ch = rep["chosen_on_dev"]["challenger"]
    b = rep["bootstrap_vs_strongest"]
    first, last = r["city_trend"][0], r["city_trend"][-1]
    out = [
        ("Trip records read", f"{rec['raw_records']:,.0f}", "reconciliation_total.raw_records"),
        ("Completed rides included", f"{rec['included']:,.0f}", "reconciliation_total.included"),
        ("Rides excluded because pickup came before request", f"{rec['negative_wait']:,.0f}", "reconciliation_total.negative_wait"),
        ("Rides that waited exactly 600 s (counted on time)", f"{rec['wait_exactly_600']:,.0f}", "reconciliation_total.wait_exactly_600"),
        (f"Late share, week of {first['week']}", f"{100 * first['late_share']:.1f}%", "city_trend[0].late_share"),
        (f"Late share, week of {last['week']}", f"{100 * last['late_share']:.1f}%", "city_trend[-1].late_share"),
        ("Zone-weeks that met the support rule", f"{z['eligible_zone_weeks']:,}", "challenge_zone_weeks.eligible_zone_weeks"),
        ("Zone-week alerts searched (rise of 2+ points)", f"{z['alerts_searched']:,}", "challenge_zone_weeks.alerts_searched"),
        ("Alerts that reversed when the mix was held constant", f"{z['counts'].get('reversal', 0)}", "challenge_zone_weeks.counts.reversal"),
        ("Alerts that shrank by half or more", f"{z['counts'].get('attenuation', 0)}", "challenge_zone_weeks.counts.attenuation"),
        ("City days searched / alert days / reversals", f"{d['days_searched']} / {d['alert_days']} / {d['counts'].get('reversal', 0)}", "challenge_city_days"),
        ("Holdout weeks", f"{b['weeks']}", "replay.bootstrap_vs_strongest.weeks"),
        ("Best possible (hindsight) over strongest baseline, holdout", f"{rep['ceiling']['holdout_oracle_over_strongest_baseline']:.2f}x", "replay.ceiling.holdout_oracle_over_strongest_baseline"),
        ("Strongest credible baseline on holdout", strong.replace("_", " "), "replay.strongest_credible_baseline_on_holdout"),
        ("Strongest baseline: share of the hindsight best captured", f"{100 * hold[strong]['capture']:.0f}%", f"replay.holdout[{strong}].capture"),
        ("Mix-adjusted ranking: share of the hindsight best captured", f"{100 * hold[ch]['capture']:.0f}%", f"replay.holdout[{ch}].capture"),
        ("Mix-adjusted ranking vs strongest baseline", f"{b['ratio']:.2f}x (90% interval {b['ratio_ci90'][0]:.2f} to {b['ratio_ci90'][1]:.2f})", "replay.bootstrap_vs_strongest"),
        ("Weeks the ranking beat / lost to the strongest baseline", f"{b['weeks_a_better']} / {b['weeks_b_better']}", "replay.bootstrap_vs_strongest"),
        ("Random five: share of the hindsight best captured", f"{100 * hold['random']['capture']:.0f}%", "replay.holdout[random].capture"),
    ]
    fc = r.get("forecast")
    if fc:
        fb, fl = fc["bootstrap_vs_strongest"], fc["bootstrap_vs_last_week_excess"]
        out += [
            ("Forecasting rankings tried in round two", f"{fc['methods_searched']}", "forecast.methods_searched"),
            ("Round two: chosen on development weeks", fc["chosen_on_dev"], "forecast.chosen_on_dev"),
            ("Round two: chosen ranking vs last week's excess, development weeks", f"{fc['dev_ratio_chosen_vs_last_week_excess']:.2f}x", "forecast.dev_ratio_chosen_vs_last_week_excess"),
            ("Round two: chosen ranking vs strongest baseline, holdout", f"{fb['ratio']:.2f}x (90% interval {fb['ratio_ci90'][0]:.2f} to {fb['ratio_ci90'][1]:.2f})", "forecast.bootstrap_vs_strongest"),
            ("Round two: chosen ranking vs last week's excess, holdout", f"{fl['ratio']:.2f}x (90% interval {fl['ratio_ci90'][0]:.2f} to {fl['ratio_ci90'][1]:.2f})", "forecast.bootstrap_vs_last_week_excess"),
            ("Round two: chosen ranking, share of the hindsight best captured", f"{100 * fc['holdout_capture_chosen']:.0f}%", "forecast.holdout_capture_chosen"),
        ]
    for key, label in (("strongest_reversal", "Strongest reversal"), ("strongest_attenuation", "Strongest attenuation")):
        for x in z[key][:1]:
            out.append((f"{label}: {x['zone_name']}, week of {str(x['week'])[:10]}",
                        f"raw {x['raw_pp']:+.1f} pp, mix {x['mix_pp']:+.1f} pp, held mix {x['within_pp']:+.1f} pp, {x['n1']:,.0f} rides",
                        f"challenge_zone_weeks.{key}"))
    h = r.get("histogram_error") or {}
    if h:
        worst = max(max(v["abs_error_p50_min"], v["abs_error_p90_min"]) for v in h.values())
        out.append(("Largest histogram percentile error (minutes)", f"{worst:.2f}", "histogram_error"))
    x = r["sql_cross_check"]
    out.append(("Largest pandas vs SQL difference in the split", f"{max(x['max_abs_diff_mix'], x['max_abs_diff_within'], x['max_abs_diff_raw_change']):.1e}", "sql_cross_check"))
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="reports/results/reliability")
    ap.add_argument("--out", default="docs/claims.md")
    a = ap.parse_args(argv)
    r = json.loads((Path(a.results) / "reliability.json").read_text())
    rows = claims(r)
    text = ["# Claims ledger", "", "Every number used in the README, case study, resume notes and interview notes, with",
            "the field of `reliability.json` it comes from. Generated by `scripts/claims_ledger.py`.", "",
            "| Claim | Value | Source field |", "|---|---|---|"]
    text += [f"| {c} | {v} | `{s}` |" for c, v, s in rows]
    Path(a.out).write_text("\n".join(text) + "\n")
    print(f"wrote {a.out} ({len(rows)} claims)")


if __name__ == "__main__":
    main()

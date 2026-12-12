"""Run the late-pickup analysis end to end on the pickup-cohort snapshot and write
reports/results/reliability/*.json (+ parquet tables for the app and the Power BI kit).

    python -m dispatch_review.reliability.run [--snapshot DIR] [--out DIR]

Every number in reports/reliability.md is read from these files by
`python -m dispatch_review.reliability.report`."""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from .. import config as cfg
from . import challenge, check, forecast, replay
from . import contract as C
from .data import Options, cells, check_months, reconciliation, source_sql, zones
from .weekly import all_candidates


def _rate(n, late):
    return float(late) / float(n) if n else float("nan")


def _jsonable(o):
    if isinstance(o, (pd.Timestamp,)):
        return str(o.date())
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return None if np.isnan(o) else float(o)
    if isinstance(o, float) and np.isnan(o):
        return None
    return str(o)


def city_trend(wk: pd.DataFrame) -> list[dict]:
    g = wk.groupby("period")[["n", "late"]].sum().reset_index()
    return [{"week": str(r.period.date()), "rides": int(r.n), "late": int(r.late),
             "late_share": _rate(r.n, r.late)} for r in g.itertuples()]


def sensitivity(src: str, con) -> list[dict]:
    rows = []
    for label, opt in [("primary", Options()), ("exclude waits > 120 min", Options(exclude_over_min=120)),
                       ("exclude waits > 60 min", Options(exclude_over_min=60)),
                       ("exclude clock-change hours", Options(exclude_dst_hours=True)),
                       ("keep duplicates", Options(include_duplicates=True))]:
        wk = cells(opt, "week", src, con)
        n, late = int(wk["n"].sum()), int(wk["late"].sum())
        cand = all_candidates(wk)
        rows.append({"variant": label, "rides": n, "late": late, "late_share": _rate(n, late),
                     "_cand": cand, "_cells": wk})
    base = rows[0]["_cand"].set_index(["week", "zone"])
    base_top = _top5_by_excess(rows[0]["_cand"])
    for r in rows:
        c = r.pop("_cand").set_index(["week", "zone"])
        r.pop("_cells")
        j = base[["within"]].merge(c[["within"]].rename(columns={"within": "within_v"}), left_index=True, right_index=True).dropna()
        r["within_corr_with_primary"] = float(j["within"].corr(j["within_v"])) if len(j) > 2 else None
        r["top5_overlap_with_primary"] = _overlap(base_top, _top5_by_excess(c.reset_index()))
    return rows


def _top5_by_excess(cand: pd.DataFrame) -> dict:
    e = cand[cand["eligible"]].sort_values(["week", "excess_late", "zone"], ascending=[True, False, True])
    return {w: set(g["zone"].head(5)) for w, g in e.groupby("week")}


def _overlap(a: dict, b: dict) -> float:
    ws = sorted(set(a) & set(b))
    return float(np.mean([len(a[w] & b[w]) / 5 for w in ws])) if ws else float("nan")


def cohort_gap(src_dir: Path, con) -> list[dict]:
    snap = src_dir
    p = con.sql(f"""select hour(pickup_hour) h, sum(n_included) n, sum(n_late) l
                    from read_parquet('{(snap / 'pickup_cohort').as_posix()}/*.parquet')
                    where pickup_hour is not null and pu_location_id between 1 and 263 group by 1""").df()
    r = con.sql(f"""select hour(request_hour) h, sum(n_included) n, sum(n_late) l
                    from read_parquet('{(snap / 'request_cohort_city').as_posix()}/*.parquet')
                    group by 1""").df()
    m = p.merge(r, on="h", suffixes=("_pickup", "_request")).sort_values("h")
    return [{"hour": int(x.h), "late_share_pickup_cohort": _rate(x.n_pickup, x.l_pickup),
             "late_share_request_cohort": _rate(x.n_request, x.l_request)} for x in m.itertuples()]


def histogram_error(src_dir: Path, con) -> dict:
    """How far histogram-interpolated median and p90 are from exact values, measured on the
    0.5% random trip samples kept in the snapshot (the only trip-level data kept)."""
    from .quantiles import EDGES_MIN, from_histogram
    out = {}
    for f in sorted((src_dir / "trip_samples").glob("random_*.parquet")):
        w = con.sql(f"""select date_diff('second', request_datetime, pickup_datetime) as wait_s
                        from read_parquet('{f.as_posix()}')
                        where request_datetime is not null and pickup_datetime >= request_datetime""").df()["wait_s"]
        counts = np.histogram(w, bins=np.array([*EDGES_MIN, 1e9]) * 60)[0]
        exact = {q: float(np.quantile(w / 60, q)) for q in (0.5, 0.9)}
        approx = {q: from_histogram(counts, q) for q in (0.5, 0.9)}
        out[f.stem.replace("random_", "")] = {
            "rides": int(len(w)),
            "p50_exact_min": exact[0.5], "p50_histogram_min": approx[0.5],
            "p90_exact_min": exact[0.9], "p90_histogram_min": approx[0.9],
            "abs_error_p50_min": abs(exact[0.5] - approx[0.5]), "abs_error_p90_min": abs(exact[0.9] - approx[0.9]),
        }
    return out


def support_coverage(cand_by_support: dict[str, pd.DataFrame]) -> list[dict]:
    rows = []
    for label, cand in cand_by_support.items():
        pos = cand["excess_late"].clip(lower=0)
        rows.append({"support": label, "eligible_zone_weeks": int(cand["eligible"].sum()),
                     "zone_weeks": int(len(cand)),
                     "share_of_rides": float(cand.loc[cand["eligible"], "n1"].sum() / cand["n1"].sum()),
                     "share_of_positive_excess": float(pos[cand["eligible"]].sum() / pos.sum())})
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="dispatch_review.reliability.run")
    ap.add_argument("--snapshot", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=cfg.REPO_ROOT / "reports" / "results" / "reliability")
    args = ap.parse_args(argv)
    t0 = time.time()
    snap = Path(args.snapshot or cfg.SNAPSHOT_DIR)
    src = source_sql(snap)
    con = duckdb.connect()
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    zi = zones(snap)
    check_months(src, con)

    rec = reconciliation(src, con)
    wk = cells(Options(), "week", src, con)
    day = cells(Options(), "day", src, con)
    cand = all_candidates(wk)
    cand = cand.merge(zi, on="zone", how="left")
    cand.to_parquet(out / "weekly_candidates.parquet", index=False)
    wk.to_parquet(out / "weekly_cells.parquet", index=False)
    day.to_parquet(out / "daily_cells.parquet", index=False)

    # independent SQL cross-check of every zone-week split
    xcheck = check.compare(cand, check.sql_decomposition(src, con))
    if xcheck["rows_unexplained"] or max(xcheck[f"max_abs_diff_{k}"] for k in ("raw_change", "mix", "within")) > 1e-9:
        raise RuntimeError(f"pandas and SQL decompositions disagree: {xcheck}")

    # city: weekly split, groupings, daily 8 AM context
    from .weekly import weeks as _weeks
    ws = _weeks(wk)
    city_weeks = []
    for w in ws[C.WEEKLY_BASELINE_WEEKS:]:
        g = challenge.grouping_check(wk, w, zi)
        first = g.iloc[0]
        city_weeks.append({"week": str(pd.Timestamp(w).date()), "raw_change": first["raw_change"],
                           "mix": first["mix"], "within": first["within"], "residual": first["residual"],
                           "within_std": first["within_std"],
                           "within_borough_grouping": g.iloc[1]["within"], "within_band_grouping": g.iloc[2]["within"]})
    days = challenge.city_days(day)
    days.to_parquet(out / "city_days.parquet", index=False)
    last_sunday = days[pd.to_datetime(days["day"]).dt.day_of_week == 6].sort_values("day").iloc[-1].to_dict()

    search_z = challenge.search_zone_weeks(cand)
    search_d = challenge.search_city_days(days)

    cov = support_coverage({f"{a}/{b}": all_candidates(wk, (a, b)) for a, b in (C.SUPPORT, *C.SUPPORT_ALTERNATIVES)})
    sens = sensitivity(src, con)
    rep = replay.evaluate(wk, zi, out)
    fc = forecast.evaluate(wk, cand, out)

    results = {
        "generated_in_seconds": None,
        "coverage": {"first_pickup_week": str(pd.Timestamp(ws[0]).date()), "last_pickup_week": str(pd.Timestamp(ws[-1]).date()),
                     "complete_weeks": len(ws), "days": int(day["period"].nunique()),
                     "file_months": rec["source_month"].tolist()},
        "reconciliation": rec.to_dict("records"),
        "reconciliation_total": rec.drop(columns="source_month").sum().to_dict(),
        "city_trend": city_trend(wk),
        "city_weeks": city_weeks,
        "last_sunday": last_sunday,
        "cohort_gap_by_hour": cohort_gap(snap, con),
        "histogram_error": histogram_error(snap, con),
        "sql_cross_check": xcheck,
        "support_coverage": cov,
        "sensitivity": sens,
        "challenge_zone_weeks": search_z,
        "challenge_city_days": search_d,
        "replay": rep,
        "forecast": fc,
    }
    results["generated_in_seconds"] = round(time.time() - t0, 1)
    (out / "reliability.json").write_text(json.dumps(results, indent=2, default=_jsonable))
    print(json.dumps({k: results[k] for k in ("coverage", "sql_cross_check", "generated_in_seconds")}, indent=2, default=_jsonable))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

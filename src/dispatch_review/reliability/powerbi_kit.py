"""Power BI kit for the late-pickup analysis: plain CSV tables in a star layout, built only from
the published results, plus a manifest. The measures, relationships and formatting are in
docs/powerbi-late-pickups.md. No .pbix file is produced here; build it in Power BI Desktop.

    python -m dispatch_review.reliability.powerbi_kit --results reports/results/reliability --out exports/powerbi-late
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import pandas as pd

from .contract import SUPPRESS_BELOW


def build(results: Path, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    cells = pd.read_parquet(results / "weekly_cells.parquet")
    cand = pd.read_parquet(results / "weekly_candidates.parquet")
    picks = pd.read_parquet(results / "replay_picks.parquet")
    weeks = pd.read_parquet(results / "replay_weeks.parquet")

    zones = (cand[["zone", "zone_name", "borough"]].drop_duplicates("zone")
             .rename(columns={"zone": "zone_key", "zone_name": "zone_name", "borough": "borough"}))
    extra = sorted(set(cells["zone"]) - set(zones["zone_key"]))
    if extra:
        zones = pd.concat([zones, pd.DataFrame({"zone_key": extra, "zone_name": "", "borough": ""})])
    all_weeks = sorted(set(pd.to_datetime(cells["period"]).dt.date) | set(pd.to_datetime(cand["week"]).dt.date))
    dim_week = pd.DataFrame({"week_key": all_weeks})
    dim_week["week_label"] = [f"Week of {w:%b %d, %Y}" for w in dim_week["week_key"]]

    fact_cells = cells.rename(columns={"period": "week_key", "zone": "zone_key", "n": "rides", "late": "late_rides"})
    fact_cells["week_key"] = pd.to_datetime(fact_cells["week_key"]).dt.date
    fact_cand = cand.rename(columns={"week": "week_key", "zone": "zone_key"}).drop(columns=["zone_name", "borough"])
    fact_cand["week_key"] = pd.to_datetime(fact_cand["week_key"]).dt.date
    # small cells stay in the tables (sums must reconcile) but carry a flag the report filters on
    fact_cand["suppressed"] = fact_cand["n1"] < SUPPRESS_BELOW
    fact_picks = picks.rename(columns={"week": "week_key", "zone": "zone_key"}).drop(columns=["borough"])
    fact_picks["week_key"] = pd.to_datetime(fact_picks["week_key"]).dt.date
    fact_weeks = weeks.rename(columns={"week": "week_key"})
    fact_weeks["week_key"] = pd.to_datetime(fact_weeks["week_key"]).dt.date

    tables = {"DimZone": zones, "DimWeek": dim_week, "FactZoneWeekCell": fact_cells,
              "FactZoneWeek": fact_cand, "FactReplayPick": fact_picks, "FactReplayWeek": fact_weeks}
    manifest = {}
    for name, df in tables.items():
        df.to_csv(out / f"{name}.csv", index=False)
        manifest[name] = {"rows": len(df), "columns": list(df.columns)}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return manifest


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default=os.environ.get("DR_RELIABILITY_DIR", "reports/results/reliability"))
    ap.add_argument("--out", default="exports/powerbi-late")
    a = ap.parse_args(argv)
    m = build(Path(a.results), Path(a.out))
    print("\n".join(f"{k}: {v['rows']:,} rows" for k, v in m.items()))


if __name__ == "__main__":
    main()

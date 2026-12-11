"""Summarise the snapshot's data-quality tables into profile.json (used by the docs and app)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import duckdb

from . import config as cfg


def profile(snapshot_dir: Path) -> dict:
    con = duckdb.connect()
    dq = con.sql(f"select * from read_parquet('{snapshot_dir}/dq_monthly/*.parquet')").df()
    agg = con.sql(f"""
        select count(*) as zone_hour_rows, sum(n_requests) as trips, sum(n_valid_wait) as valid_waits,
               min(request_hour) as first_hour, max(request_hour) as last_hour,
               count(distinct pu_location_id) as pickup_zones
        from read_parquet('{snapshot_dir}/zone_hour_pickups/*.parquet')""").df()
    by_company = con.sql(f"""
        select license_num, sum(n_rows) n_rows, sum(n_duplicate) n_duplicate,
               sum(n_missing_on_scene) n_missing_on_scene, sum(n_negative_wait) n_negative_wait,
               sum(n_over_max_wait) n_over_max_wait, sum(n_wait_over_60m) n_wait_over_60m,
               sum(n_unknown_zone) n_unknown_zone, sum(n_out_of_month) n_out_of_month,
               sum(n_dst_corrected) n_dst_corrected, sum(n_dst_ambiguous) n_dst_ambiguous,
               sum(n_on_scene_out_of_order) n_on_scene_out_of_order, sum(n_valid_wait) n_valid_wait
        from read_parquet('{snapshot_dir}/dq_monthly/*.parquet') group by 1 order by 1""").df()
    man_path = snapshot_dir / "raw_manifest.json"
    manifest = json.loads(man_path.read_text()) if man_path.exists() else {}
    return {
        "totals": json.loads(agg.to_json(orient="records", date_format="iso"))[0],
        "by_company": json.loads(by_company.to_json(orient="records")),
        "by_month_company": json.loads(dq.to_json(orient="records", date_format="iso")),
        "raw_files": manifest.get("files", {}),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", type=Path, default=cfg.SNAPSHOT_DIR)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    args.out.write_text(json.dumps(profile(args.snapshot), indent=2, default=str))


if __name__ == "__main__":
    main()

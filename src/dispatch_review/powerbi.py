"""Power BI-ready export: a star schema written as Parquet files.

Facts keep additive columns (sums and counts), so a report computes weighted means the
same way the warehouse does, and slicing by any dimension stays correct. See
docs/powerbi-model.md for relationships and DAX measures.

    python -m dispatch_review.powerbi --out exports/powerbi
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import duckdb

from dispatch_review import config as cfg

TABLES: dict[str, str] = {
    "DimDate": """
        select date_day as date_key, day_of_week, day_name, is_weekend, is_holiday, holiday_name,
               week_start, year_month, day_type
        from marts.dim_date""",
    "DimZone": """
        select location_id as zone_key, zone_name, borough, service_zone, lat, lon, area_sq_mi,
               is_airport, is_unknown
        from marts.dim_zone""",
    "DimDaypart": """
        select daypart as daypart_key, min(daypart_order) as daypart_order,
               min(hour_of_day) as first_hour, max(hour_of_day) as last_hour
        from marts.dim_hour group by daypart""",
    "DimHour": """
        select hour_of_day as hour_key, hour_label, daypart as daypart_key from marts.dim_hour""",
    "DimCompany": """
        select license_num as company_key, company_name from marts.dim_company""",
    # One row per zone x daypart x day, with the expectation and decomposition from the
    # reporting layer. Additive columns first; ratio columns are for row-level display only.
    "FactZoneDaypartDaily": """
        select request_date as date_key, location_id as zone_key, daypart as daypart_key,
               cast(n_requests as bigint) as n_requests,
               cast(n_valid_wait as bigint) as n_valid_wait,
               cast(sum_wait_s as bigint) as sum_wait_s,
               cast(n_long_wait as bigint) as n_long_wait,
               cast(n_excluded_wait as bigint) as n_excluded_wait,
               cast(n_on_scene as bigint) as n_on_scene,
               cast(sum_dispatch_s as bigint) as sum_dispatch_s,
               cast(sum_boarding_s as bigint) as sum_boarding_s,
               cast(n_requests_uber as bigint) as n_requests_uber,
               cast(n_requests_lyft as bigint) as n_requests_lyft,
               cast(n_dropoffs_prev_hour as bigint) as n_dropoffs_prev_hour,
               -- weighted sums for the expectation and decomposition, with their own
               -- denominators: cells without a baseline or mix expectation drop out of both
               case when base_wait_mean_min is null then 0 else n_valid_wait end::bigint
                   as n_valid_wait_with_baseline,
               case when expected_mix_wait_min is null or base_wait_mean_min is null then 0
                    else n_valid_wait end::bigint as n_valid_wait_with_mix,
               coalesce(base_wait_mean_min * n_valid_wait, 0) as expected_wait_min_x_trips,
               case when base_wait_mean_min is null then 0 else sum_wait_s end::bigint
                   as sum_wait_s_with_baseline,
               coalesce(mix_effect_min * n_valid_wait, 0) as mix_effect_rider_min,
               coalesce(performance_effect_min * n_valid_wait, 0) as performance_effect_rider_min,
               excess_rider_minutes,
               is_flagged,
               wait_mean_min, wait_p50_min, wait_p90_min, base_wait_mean_min,
               excess_wait_min, mix_effect_min, performance_effect_min, performance_z,
               precip_mm, snowfall_cm, avg_temp_c
        from reporting.rpt_zone_daypart_problems""",
    "FactZoneHour": """
        select request_date as date_key, hour_of_day::integer as hour_key, location_id as zone_key,
               license_num as company_key, is_wav_request,
               cast(n_requests as bigint) as n_requests,
               cast(n_valid_wait as bigint) as n_valid_wait,
               cast(sum_wait_s as bigint) as sum_wait_s,
               cast(n_long_wait as bigint) as n_long_wait,
               cast(n_on_scene as bigint) as n_on_scene,
               cast(sum_dispatch_s as bigint) as sum_dispatch_s,
               sum_trip_miles, sum_base_fare
        from marts.fct_zone_hour""",
    "FactDailyPriorities": """
        select review_for_date as date_key, briefing_date, priority_rank, location_id as zone_key,
               daypart as daypart_key, priority_score, severity_score, volume_score,
               persistence_score, confidence_score, primary_driver, recommended_action,
               cast(n_requests as bigint) as n_requests, wait_mean_min, base_wait_mean_min,
               excess_wait_min, mix_effect_min, performance_effect_min, performance_z,
               excess_rider_minutes, cast(flagged_days_in_window as bigint) as flagged_days_in_window
        from reporting.rpt_daily_priorities""",
    "FactWeatherHourly": """
        select cast(weather_hour_local as date) as date_key, hour(weather_hour_local) as hour_key,
               weather_hour_local, temperature_c, precipitation_mm, snowfall_cm, wind_speed_kmh,
               is_wet_hour, is_heavy_precip_hour, is_snow_hour
        from marts.fct_weather_hourly""",
}


def export(out_dir: str | Path, warehouse: str | Path | None = None) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = str(warehouse or os.environ.get("DR_WAREHOUSE") or cfg.WAREHOUSE_PATH)
    con = duckdb.connect(path, read_only=True)
    tables: dict[str, dict] = {}
    manifest = {"warehouse": Path(path).name, "tables": tables}
    try:
        for name, sql in TABLES.items():
            target = out / f"{name}.parquet"
            tmp = out / f".{name}.parquet.tmp"
            con.execute(f"copy ({sql}) to '{tmp.as_posix()}' (format parquet, compression zstd)")
            os.replace(tmp, target)
            rows = (con.execute(f"select count(*) from read_parquet('{target.as_posix()}')").fetchone() or (0,))[0]
            cols = [r[0] for r in con.execute(f"describe select * from read_parquet('{target.as_posix()}')").fetchall()]
            tables[name] = {"file": target.name, "rows": rows, "columns": cols}
    finally:
        con.close()
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str))
    return manifest


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", default="exports/powerbi")
    p.add_argument("--warehouse", default=None)
    a = p.parse_args(argv)
    m = export(a.out, a.warehouse)
    for name, t in m["tables"].items():
        print(f"{name:24s} {t['rows']:>10,} rows")


if __name__ == "__main__":
    main()

"""Generate docs/data-dictionary.md from the built warehouse (column names and types) plus the
descriptions below. Run after `dbt build`:

    python scripts/data_dictionary.py [--warehouse path] [--check]

--check exits 1 if a column in the marts or reporting layers has no description, so CI
catches a new column that nobody documented.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import duckdb
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from dispatch_review import config as cfg  # noqa: E402

TABLES = {
    "staging": "One view per source, renamed and typed. No business logic.",
    "intermediate": "Validated trips (duplicates, timestamps, DST, quality flags) and incremental hourly aggregates.",
    "marts": "Star schema: conformed dimensions and additive facts.",
    "reporting": "Baselines, mix-vs-performance decomposition, flags, priority scores and actions.",
}
DOCUMENTED = ("marts", "reporting")

TABLE_NOTES = {
    "dim_date": "One row per calendar day in the data, with weekday and NY holidays.",
    "dim_hour": "Hour of day mapped to the five dayparts.",
    "dim_zone": "TLC taxi zones with centroids (lat/lon) and area.",
    "dim_company": "High-volume for-hire service licences (Uber, Lyft, ...).",
    "fct_zone_hour": "Request hour x pickup zone x company x WAV request. All measures additive.",
    "fct_zone_hour_dropoffs": "Dropoffs per zone and hour, used as a supply proxy.",
    "fct_zone_daypart_daily": "Zone x daypart x day: demand, wait distribution, dispatch, supply and weather.",
    "fct_weather_hourly": "Modelled hourly weather for Central Park (Open-Meteo).",
    "rpt_zone_daypart_problems": "Every zone x daypart x day with its baseline, decomposition and flag.",
    "rpt_daily_priorities": "Flagged problems ranked per review date (the 8 AM list is rank 1-5).",
    "rpt_city_daily": "Citywide daily figures per daypart, used for the overview and the briefing.",
    "rpt_weather_crosscheck": "Modelled weather against the NOAA Central Park station, by day.",
}

D = {
    # keys
    "zone_hour_key": "Surrogate key: request hour, zone, company, WAV flag.",
    "zone_dropoff_hour_key": "Surrogate key: dropoff hour and zone.",
    "zone_daypart_key": "Surrogate key: date, zone, daypart.",
    "location_id": "TLC taxi zone id (1-263; 264 Unknown, 265 Outside NYC).",
    "license_num": "HVFHS licence: HV0002 Juno, HV0003 Uber, HV0004 Via, HV0005 Lyft.",
    "request_date": "Local service date of the request.",
    "request_hour": "Local request time truncated to the hour.",
    "review_for_date": "Service date the problem happened on.",
    "briefing_date": "Morning the problem is reviewed (review_for_date + 1 day).",
    # calendar and zone attributes
    "date_day": "Calendar date.", "day_of_week": "ISO weekday, 1 = Monday.", "day_name": "Weekday name.",
    "is_weekend": "Saturday or Sunday.", "is_holiday": "New York State or federal holiday.",
    "holiday_name": "Holiday name, if any.", "week_start": "Monday of the week.",
    "year_month": "YYYY-MM.", "day_type": "weekday or weekend_or_holiday.",
    "hour_of_day": "Hour of day, 0-23.", "daypart": "overnight 0-6, am_peak 6-10, midday 10-16, pm_peak 16-20, evening 20-24.",
    "daypart_order": "Sort order of the daypart.", "hour_label": "Display label for the hour.",
    "borough": "Borough of the zone.", "zone_name": "TLC zone name.", "service_zone": "TLC service zone.",
    "lat": "Zone centroid latitude.", "lon": "Zone centroid longitude.", "area_sq_mi": "Zone area, square miles.",
    "is_airport": "JFK, LaGuardia or Newark.", "is_unknown": "Zone 264 or 265 (no real location).",
    "company_name": "Company behind the licence.", "is_active_in_period": "Licence has trips in the loaded data.",
    "is_wav_request": "Rider requested a wheelchair-accessible vehicle.",
    # counts
    "n_requests": "Trips requested (deduplicated).",
    "n_valid_wait": "Trips with a usable wait (0-45 min, both timestamps present, not DST-ambiguous).",
    "n_long_wait": "Valid trips that waited more than 10 min.",
    "n_negative_wait": "Trips whose pickup is before the request (excluded).",
    "n_over_max_wait": "Trips with a wait above 45 min (excluded from means; see the tail columns).",
    "n_tail_wait": "Trips with a wait between 45 and 60 min (kept for the sensitivity check).",
    "n_dst_ambiguous": "Trips in the repeated 1 AM hour at the fall DST change (excluded).",
    "n_excluded_wait": "Requests without a valid wait, any reason.",
    "n_on_scene": "Valid trips with an on-scene time between request and pickup.",
    "n_requests_uber": "Requests on HV0003.", "n_requests_lyft": "Requests on HV0005.",
    "n_requests_wav": "WAV requests.", "n_airport_fee": "Trips charged the airport fee.",
    "n_shared_request": "Shared-ride requests.", "n_wav_match": "Trips served by a WAV.",
    "n_access_a_ride": "Trips administered for Access-A-Ride.",
    "n_dropoffs": "Dropoffs in the zone and hour.",
    "n_dropoffs_prev_hour": "Dropoffs in the zone in the hour before each requested hour (supply proxy).",
    "n_active_hours": "Hours of the daypart with at least one request.",
    "n_wet_hours": "Hours of the daypart with at least 0.5 mm of precipitation.",
    "n_flagged_cells": "Zone-dayparts flagged on the day.",
    # sums (additive)
    "sum_wait_s": "Sum of valid waits, seconds.", "sum_wait_sq_min": "Sum of squared valid waits, minutes squared (for SD).",
    "sum_tail_wait_s": "Sum of 45-60 min waits, seconds.", "sum_tail_wait_sq_min": "Sum of squared 45-60 min waits.",
    "sum_dispatch_s": "Sum of request-to-on-scene times, seconds.", "sum_boarding_s": "Sum of on-scene-to-pickup times, seconds.",
    "sum_trip_miles": "Sum of trip miles.", "sum_trip_time_s": "Sum of trip durations, seconds.",
    "sum_base_fare": "Sum of base passenger fares, USD.", "sum_driver_pay": "Sum of driver pay, USD.",
    # wait distribution
    "wait_mean_min": "Mean wait from request to pickup, minutes (valid trips).",
    "wait_sd_min": "Standard deviation of the wait, minutes.",
    "wait_p50_min": "Median wait, minutes (from a 25-bin histogram, interpolated).",
    "wait_p90_min": "90th-percentile wait, minutes (histogram, interpolated).",
    "long_wait_share": "Share of valid trips waiting more than 10 min.",
    "excluded_share": "Share of requests without a valid wait.",
    "dispatch_mean_min": "Mean request-to-on-scene time, minutes.",
    "boarding_mean_min": "Mean on-scene-to-pickup time, minutes.",
    "fare_per_mile": "Base fare per mile, USD (a surge-pricing proxy).",
    "supply_ratio": "Dropoffs in the previous hour per request.",
    "uber_share": "Share of requests on Uber.",
    **{f"wait_bin_{i:02d}": f"Valid trips with a wait in histogram bin {i} (see the wait_histogram macro)." for i in range(25)},
    # weather
    "precip_mm": "Precipitation over the daypart, mm.", "max_hourly_precip_mm": "Wettest hour of the daypart, mm.",
    "snowfall_cm": "Snowfall, cm.", "avg_temp_c": "Mean temperature, deg C.",
    "weather_hour_local": "Hour, New York local time.", "temperature_c": "Air temperature at 2 m, deg C.",
    "precipitation_mm": "Precipitation in the hour, mm.", "wind_speed_kmh": "Wind speed at 10 m, km/h.",
    "weather_code": "WMO weather code.", "is_wet_hour": "Precipitation >= 0.5 mm.",
    "is_heavy_precip_hour": "Precipitation >= 4 mm.", "is_snow_hour": "Any snowfall.",
    "obs_date": "Observation date.", "modelled_precip_mm": "Open-Meteo daily precipitation, mm.",
    "station_precip_mm": "NOAA station daily precipitation, mm.", "modelled_mean_temp_c": "Open-Meteo daily mean temperature.",
    "station_mid_temp_c": "NOAA (Tmax + Tmin) / 2.", "wet_day_agrees": "Both sources agree on whether the day was wet (>= 1 mm).",
    "tmax_c": "NOAA daily maximum temperature.", "tmin_c": "NOAA daily minimum temperature.",
    # baseline and decomposition
    "base_n_days": "Same-weekday days found in the 4-week baseline (0-4).",
    "base_wait_mean_min": "Baseline mean wait: same weekday, previous 4 weeks, minutes.",
    "base_long_wait_share": "Baseline long-wait share.", "base_requests_per_day": "Baseline requests per day.",
    "base_dispatch_mean_min": "Baseline dispatch time.", "base_boarding_mean_min": "Baseline boarding time.",
    "base_supply_ratio": "Baseline supply ratio.", "base_fare_per_mile": "Baseline fare per mile.",
    "expected_mix_wait_min": "Wait expected from today's hour x company x WAV mix at baseline per-component waits.",
    "mix_coverage": "Share of today's valid trips whose component has a baseline.",
    "excess_wait_min": "Actual minus baseline mean wait (= mix effect + performance effect).",
    "mix_effect_min": "Part of the excess explained by a change in demand composition.",
    "performance_effect_min": "Part of the excess not explained by composition: what operations can act on.",
    "effect_se_min": "Standard error of actual minus baseline (Welch).",
    "performance_z": "performance_effect_min / effect_se_min.",
    "excess_rider_minutes": "max(performance effect, 0) x valid trips: rider-minutes lost to slower service.",
    "demand_change_pct": "Requests vs baseline requests per day, minus 1.",
    "dispatch_delta_min": "Dispatch time minus baseline.", "boarding_delta_min": "Boarding time minus baseline.",
    "supply_ratio_change_pct": "Supply ratio vs baseline, minus 1.",
    "fare_per_mile_change_pct": "Fare per mile vs baseline, minus 1.",
    "on_scene_coverage": "Share of valid trips with a usable on-scene time.",
    "is_flagged": "Known zone, >= 2 baseline days, >= 30 valid trips, performance effect >= 1 min and z >= 2.",
    "flagged_excess_rider_minutes": "Excess rider-minutes in flagged cells.",
    # priorities
    "priority_rank": "Rank within the review date (1 = investigate first).",
    "priority_score": "0.35 severity + 0.25 volume + 0.25 persistence + 0.15 confidence.",
    "severity_score": "Performance effect / 5 min, capped at 1.",
    "volume_score": "ln(1 + valid trips) / ln(2001), capped at 1.",
    "persistence_score": "Days flagged in the last 7 / 7.",
    "confidence_score": "z / 6 capped at 1, times the share of requests with a valid wait.",
    "flagged_days_in_window": "Days the same zone-daypart was flagged in the last 7 (incl. today).",
    "primary_driver": "Rule-based likely cause: driver_supply_shortfall, pickup_friction, demand_surge, weather, slow_dispatch, unexplained.",
    "recommended_action": "First action for the driver, written for an operations manager.",
    "dropoff_hour": "Local dropoff time truncated to the hour.", "dropoff_date": "Local dropoff date.",
}
# Baseline totals: the same measure summed over the same weekday in the previous 4 weeks.
_BASE_ALIASES = {"n_valid": "n_valid_wait", "n_long": "n_long_wait", "sum_fare": "sum_base_fare",
                 "sum_miles": "sum_trip_miles"}
for _col in ["n_valid", "sum_wait_s", "sum_wait_sq_min", "n_long", "n_requests", "n_on_scene",
             "sum_dispatch_s", "sum_boarding_s", "n_dropoffs", "sum_fare", "sum_miles"]:
    _src = D[_BASE_ALIASES.get(_col, _col)]
    D.setdefault(f"base_{_col}", "Baseline total (same weekday, previous 4 weeks): " + _src[0].lower() + _src[1:])


def yaml_descriptions() -> dict:
    """Column descriptions written in the dbt YAML, by (table, column). They take precedence over D,
    because the same column name can mean different things in different tables."""
    out = {}
    for f in (ROOT / "dbt" / "models").glob("*/_*.yml"):
        for m in (yaml.safe_load(f.read_text()) or {}).get("models", []):
            if m.get("description"):
                out[(m["name"], None)] = " ".join(str(m["description"]).split())
            for c in m.get("columns", []) or []:
                if c.get("description"):
                    out[(m["name"], c["name"])] = " ".join(str(c["description"]).split())
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--warehouse", default=os.environ.get("DR_WAREHOUSE") or str(cfg.WAREHOUSE_PATH))
    ap.add_argument("--out", default=str(ROOT / "docs" / "data-dictionary.md"))
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    con = duckdb.connect(a.warehouse, read_only=True)
    cols = con.execute("""select table_schema, table_name, column_name, data_type
                          from information_schema.columns
                          where table_schema in ('staging','intermediate','marts','reporting')
                          order by case table_schema when 'staging' then 1 when 'intermediate' then 2
                                   when 'marts' then 3 else 4 end, table_name, ordinal_position""").fetchall()
    missing, lines = [], ["# Data dictionary", "",
                          "Generated by `scripts/data_dictionary.py` from the built warehouse. Times are New York local.",
                          "Waits are request to pickup. Valid wait: 0-45 min, both timestamps present, not a duplicate,",
                          "not in the repeated DST hour. Long wait: more than 10 min. Sources: docs/sources.md.", "",
                          "Analysis window: request dates inside the loaded source months (the `coverage_bounds`",
                          "macro); the few trips requested the evening before the first month are left out of the",
                          "marts. The spring-forward hour (2 AM on the March DST date) does not exist in local time,",
                          "so it has no weather row; the source data still holds a few trips stamped inside it (4 in",
                          "the Nov 2025 to Oct 2026 data), which are kept.", ""]
    ydesc = yaml_descriptions()
    current = None
    for schema, table, col, typ in cols:
        if schema not in DOCUMENTED:
            continue
        if (schema, table) != current:
            current = (schema, table)
            lines += ["", f"## {schema}.{table}", "", TABLE_NOTES.get(table, ydesc.get((table, None), "")), "",
                      "| Column | Type | Description |", "|---|---|---|"]
        desc = ydesc.get((table, col)) or D.get(col, "")
        if not desc:
            missing.append(f"{schema}.{table}.{col}")
        lines.append(f"| `{col}` | {typ.lower()} | {desc} |")
    lines += ["", "## Upstream layers", ""]
    for schema in ("staging", "intermediate"):
        tabs = sorted({t for s, t, _, _ in cols if s == schema})
        lines.append(f"- **{schema}**: {TABLES[schema]} Tables: " + ", ".join(f"`{t}`" for t in tabs) + ".")
    con.close()
    if a.check:
        if missing:
            print("Undocumented columns:\n  " + "\n  ".join(missing))
            return 1
        print("All mart and reporting columns documented.")
        return 0
    Path(a.out).write_text("\n".join(lines) + "\n")
    print(f"wrote {a.out}; undocumented: {len(missing)}")
    for m in missing:
        print("  ", m)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Load the analysis panels from the warehouse."""
from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd

from .. import config as cfg

COMPONENT_KEYS = ["request_date", "location_id", "daypart", "hour_of_day", "license_num", "is_wav_request"]
COMPONENT_MEASURES = ["n_requests", "n_valid_wait", "sum_wait_s", "sum_wait_sq_min",
                      "n_long_wait", "n_tail_wait", "sum_tail_wait_s", "sum_tail_wait_sq_min"]


def connect(path: Path | None = None) -> duckdb.DuckDBPyConnection:
    return duckdb.connect(str(path or cfg.WAREHOUSE_PATH), read_only=True)


def components(con, start=None, end=None) -> pd.DataFrame:
    """Zone x hour x company x WAV-request cells: the grain the mix adjustment works at."""
    where = []
    if start is not None:
        where.append(f"f.request_date >= date '{pd.Timestamp(start).date()}'")
    if end is not None:
        where.append(f"f.request_date <= date '{pd.Timestamp(end).date()}'")
    w = ("where " + " and ".join(where)) if where else ""
    df = con.sql(f"""
        select f.request_date, f.location_id, h.daypart, f.hour_of_day, f.license_num, f.is_wav_request,
               {", ".join(f"coalesce(f.{m}, 0)::double as {m}" for m in COMPONENT_MEASURES)},
               (coalesce(f.n_negative_wait, 0) + coalesce(f.n_over_max_wait, 0)
                + coalesce(f.n_dst_ambiguous, 0))::double as n_excluded_wait
        from marts.fct_zone_hour f join marts.dim_hour h using (hour_of_day) {w}
        order by 1, 2, 4, 5, 6  -- fixed row order: seeded sampling must not depend on scan order
    """).df()
    df["request_date"] = pd.to_datetime(df["request_date"])
    return df


def cell_context(con) -> pd.DataFrame:
    """Per date x zone x daypart context used as model features (no same-day wait outcomes)."""
    df = con.sql("""
        select f.request_date, f.location_id, f.daypart, f.day_of_week, f.is_weekend, f.is_holiday, f.day_type,
               f.n_requests_uber, f.n_requests_lyft, f.n_requests_wav, f.n_airport_fee,
               f.n_dropoffs_prev_hour, f.supply_ratio, f.precip_mm, f.max_hourly_precip_mm,
               f.snowfall_cm, f.avg_temp_c, f.n_wet_hours, f.n_active_hours,
               f.dispatch_mean_min, f.boarding_mean_min, f.n_on_scene,
               z.zone_name, z.borough, z.is_airport, z.is_unknown
        from marts.fct_zone_daypart_daily f join marts.dim_zone z using (location_id)
        order by 1, 2, 3
    """).df()
    df["request_date"] = pd.to_datetime(df["request_date"])
    return df


def zones(con) -> pd.DataFrame:
    return con.sql("select * from marts.dim_zone").df()

"""Load the pickup-cohort aggregate into analysis tables.

Reads the snapshot parquet files directly (data/snapshot/pickup_cohort/*.parquet), or the
warehouse table when a connection is given, so the replay runs without building dbt first."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import duckdb
import pandas as pd

from .. import config as cfg
from . import contract as C


@dataclass(frozen=True)
class Options:
    """Sensitivity switches. Defaults are the metric contract's primary definition."""
    exclude_over_min: int | None = None   # 60 or 120: drop included rides waiting longer
    exclude_dst_hours: bool = False       # drop 01:00-03:59 pickups on clock-change dates
    include_duplicates: bool = False      # keep duplicate records that would otherwise count


def source_sql(snapshot_dir: Path | None = None) -> str:
    snap = Path(snapshot_dir or cfg.SNAPSHOT_DIR)
    return f"read_parquet('{(snap / 'pickup_cohort').as_posix()}/*.parquet')"


def _measures(opt: Options) -> tuple[str, str]:
    n = "n_included"
    late = "n_late"
    if opt.include_duplicates:
        n += " + n_dup_includable"
        late += " + n_dup_late"
    if opt.exclude_over_min == 60:
        n += " - n_wait_over_60m"
        late += " - n_wait_over_60m"      # every ride over 60 minutes is late
    elif opt.exclude_over_min == 120:
        n += " - n_wait_over_120m"
        late += " - n_wait_over_120m"
    elif opt.exclude_over_min is not None:
        raise ValueError("exclude_over_min must be 60, 120 or None")
    return n, late


def _dst_filter(opt: Options) -> str:
    if not opt.exclude_dst_hours:
        return "true"
    dates = ", ".join(f"date '{d}'" for d in C.DST_DATES)
    hours = ", ".join(str(h) for h in C.DST_AFFECTED_HOURS)
    return f"not (cast(pickup_hour as date) in ({dates}) and hour(pickup_hour) in ({hours}))"


def cells(opt: Options = Options(), grain: str = "week", src: str | None = None,
          con: duckdb.DuckDBPyConnection | None = None) -> pd.DataFrame:
    """Rides and late rides by period x zone x time band x provider.

    grain 'week' (Monday-start) or 'day'. Only complete periods inside the data window are kept."""
    src = src or source_sql()
    con = con or duckdb.connect()
    n, late = _measures(opt)
    period = "date_trunc('week', pickup_hour)" if grain == "week" else "date_trunc('day', pickup_hour)"
    df = con.sql(f"""
        select cast({period} as date) as period, pu_location_id as zone, {C.TIME_BAND_SQL} as band,
               license_num as provider, sum({n})::bigint as n, sum({late})::bigint as late
        from {src}
        where pickup_hour is not null and pu_location_id between 1 and 263 and {_dst_filter(opt)}
        group by all having sum({n}) > 0
        order by 1, 2, 3, 4
    """).df()
    df["period"] = pd.to_datetime(df["period"])
    first, last = con.sql(f"select min(pickup_hour), max(pickup_hour) from {src} where pickup_hour is not null").fetchone() or (None, None)
    first, last = pd.Timestamp(first), pd.Timestamp(last)
    if grain == "week":
        complete = (df["period"] >= first.normalize()) & (df["period"] + pd.Timedelta(days=7) <= last.normalize() + pd.Timedelta(days=1))
    else:
        complete = (df["period"] >= first.normalize()) & (df["period"] <= last.normalize())
    return df[complete].reset_index(drop=True)


def zones(snapshot_dir: Path | None = None) -> pd.DataFrame:
    snap = Path(snapshot_dir or cfg.SNAPSHOT_DIR)
    z = pd.read_csv(snap / "reference" / "taxi_zone_lookup.csv")
    dup = z.loc[z["LocationID"].duplicated(), "LocationID"].tolist()
    if dup:   # a repeated key would multiply every ride in that zone when joined
        raise ValueError(f"zone lookup repeats LocationID {dup}; refusing to join")
    return z.rename(columns={"LocationID": "zone", "Borough": "borough", "Zone": "zone_name"})[
        ["zone", "borough", "zone_name"]]


class MissingMonth(ValueError):
    pass


def check_months(src: str | None = None, con: duckdb.DuckDBPyConnection | None = None) -> list[str]:
    """File months must be contiguous: a missing month would read as a month with no rides and
    drag every baseline that spans it. Returns the months, or raises MissingMonth."""
    src = src or source_sql()
    con = con or duckdb.connect()
    months = [r[0] for r in con.sql(f"select distinct source_month from {src} order by 1").fetchall()]
    want = pd.period_range(months[0], months[-1], freq="M").strftime("%Y-%m").tolist() if months else []
    gap = sorted(set(want) - set(months))
    if gap:
        raise MissingMonth(f"months missing between {months[0]} and {months[-1]}: {gap}")
    return months


def reconciliation(src: str | None = None, con: duckdb.DuckDBPyConnection | None = None) -> pd.DataFrame:
    """The waterfall per file month: raw records -> each disjoint primary exclusion -> included,
    plus secondary flags on included rides and the duplicate sensitivity."""
    src = src or source_sql()
    con = con or duckdb.connect()
    return con.sql(f"""
        select source_month, sum(n_rows) as raw_records, sum(n_duplicate) as duplicate,
               sum(n_missing_pickup) as missing_pickup, sum(n_missing_request) as missing_request,
               sum(n_unknown_zone) as unknown_zone, sum(n_dst_ambiguous) as dst_ambiguous,
               sum(n_negative_wait) as negative_wait, sum(n_included) as included,
               sum(n_late) as late, sum(n_wait_exactly_600) as wait_exactly_600,
               sum(n_wait_over_60m) as over_60m, sum(n_wait_over_120m) as over_120m,
               sum(n_missing_on_scene) as missing_on_scene, sum(n_dst_corrected) as dst_corrected,
               sum(n_out_of_month) as pickup_outside_file_month,
               sum(n_dup_includable) as dup_includable, sum(n_dup_late) as dup_late
        from {src} group by 1 order by 1
    """).df()

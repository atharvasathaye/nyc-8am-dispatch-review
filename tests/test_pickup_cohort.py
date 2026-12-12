"""The pickup-cohort aggregate against an independent pandas computation on the raw fixture.

Checks the metric contract: late = wait > 600 s (600 s on time, 601 s late), disjoint primary
exclusion reasons that add up to every raw record, long waits kept (not capped), and the
duplicate-sensitivity columns."""
from __future__ import annotations

import duckdb
import pandas as pd
import pytest

pytestmark = pytest.mark.slow
DST_TRIP = pd.Timestamp("2026-03-08 01:55:00")


def _raw(built_fixture) -> pd.DataFrame:
    raw = built_fixture["data_dir"] / "raw" / "trips"
    c = duckdb.connect()
    try:
        return c.sql(f"select * from read_parquet('{raw}/*.parquet')").df()
    finally:
        c.close()


def _independent(df: pd.DataFrame) -> pd.DataFrame:
    """Pandas re-implementation of the inclusion rules. The fixture has one trip across the
    spring-forward gap (01:55 -> 03:05 on the clock, 10 real minutes); it is corrected here by hand."""
    key = ["hvfhs_license_num", "dispatching_base_num", "request_datetime", "pickup_datetime",
           "dropoff_datetime", "PULocationID", "DOLocationID", "trip_miles", "base_passenger_fare"]
    df = df.copy()
    df["is_dup"] = df.duplicated(subset=key, keep="first")
    df["wait_s"] = (df["pickup_datetime"] - df["request_datetime"]).dt.total_seconds()
    df.loc[df["request_datetime"] == DST_TRIP, "wait_s"] -= 3600
    ok = (~df["is_dup"] & df["pickup_datetime"].notna() & df["request_datetime"].notna()
          & df["PULocationID"].between(1, 263) & (df["wait_s"] >= 0))
    inc = df[ok].copy()
    inc["pickup_hour"] = inc["pickup_datetime"].dt.floor("h")
    return inc


def test_reconciliation_adds_up_to_every_raw_record(con, built_fixture):
    n_raw = len(_raw(built_fixture))
    r = con.sql("""select sum(n_rows), sum(n_duplicate + n_missing_pickup + n_missing_request
                   + n_unknown_zone + n_dst_ambiguous + n_negative_wait + n_included)
                   from intermediate.int_trips__pickup_cohort""").fetchone()
    assert r[0] == n_raw and r[1] == n_raw


def test_included_and_late_match_independent_count(con, built_fixture):
    inc = _independent(_raw(built_fixture))
    n_inc, n_late = con.sql("select sum(n_included), sum(n_late) from intermediate.int_trips__pickup_cohort").fetchone()
    assert n_inc == len(inc)
    # includes the DST-spanning trip: 70 minutes on the clock, exactly 600 s really, so on time
    assert n_late == (inc["wait_s"] > 600).sum()


def test_exact_threshold_600_is_on_time_601_is_late(con, built_fixture):
    inc = _independent(_raw(built_fixture))
    n600 = con.sql("select sum(n_wait_exactly_600) from intermediate.int_trips__pickup_cohort").fetchone()[0]
    # at least the four planted 600 s rides; whole-second rounding makes more by chance
    assert n600 == (inc["wait_s"] == 600).sum() >= 4
    assert (inc["wait_s"] == 601).sum() >= 4  # counted as late by the total check above


def test_long_waits_are_kept_not_capped(con, built_fixture):
    inc = _independent(_raw(built_fixture))
    n60, n120 = con.sql("""select sum(n_wait_over_60m), sum(n_wait_over_120m)
                           from intermediate.int_trips__pickup_cohort""").fetchone()
    assert n60 == (inc["wait_s"] > 3600).sum() > 0
    assert n120 == (inc["wait_s"] > 7200).sum() > 0


def test_zone_hour_late_counts_match(con, built_fixture):
    inc = _independent(_raw(built_fixture))
    ref = (inc.assign(late=inc["wait_s"] > 600)
              .groupby(["pickup_hour", "PULocationID", "hvfhs_license_num"])["late"]
              .agg(["size", "sum"]).reset_index())
    got = con.sql("""select pickup_hour, pu_location_id as "PULocationID", license_num as hvfhs_license_num,
                            sum(n_included) as n, sum(n_late) as l
                     from intermediate.int_trips__pickup_cohort where n_included > 0
                     group by all""").df()
    m = ref.merge(got, on=["pickup_hour", "PULocationID", "hvfhs_license_num"], how="outer")
    assert m.isna().sum().sum() == 0
    assert (m["size"] == m["n"]).all() and (m["sum"] == m["l"]).all()


def test_duplicate_sensitivity_columns(con, built_fixture):
    df = _raw(built_fixture)
    key = ["hvfhs_license_num", "dispatching_base_num", "request_datetime", "pickup_datetime",
           "dropoff_datetime", "PULocationID", "DOLocationID", "trip_miles", "base_passenger_fare"]
    d = df[df.duplicated(subset=key, keep="first")].copy()
    w = (d["pickup_datetime"] - d["request_datetime"]).dt.total_seconds()
    ok = d["PULocationID"].between(1, 263) & (w >= 0)
    n_dup, n_inc, n_late = con.sql("""select sum(n_duplicate), sum(n_dup_includable), sum(n_dup_late)
                                      from intermediate.int_trips__pickup_cohort""").fetchone()
    assert n_dup == len(d) and n_inc == ok.sum() and n_late == (ok & (w > 600)).sum()

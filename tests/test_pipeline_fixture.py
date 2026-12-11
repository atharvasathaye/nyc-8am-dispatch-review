"""End-to-end checks on the synthetic fixture: the planted defects must be found and the
planted delay problem must come out on top."""
from __future__ import annotations

import os

import duckdb
import pytest

from dispatch_review import pipeline

pytestmark = pytest.mark.slow


def test_planted_problem_ranks_first(con, built_fixture):
    planted = built_fixture["info"]["planted"]
    row = con.sql(f"""
        select location_id, daypart, priority_rank, primary_driver, performance_effect_min
        from reporting.rpt_daily_priorities where review_for_date = '{planted['date']}'
        order by priority_rank limit 1""").fetchone()
    assert row[0] == planted["zone"] and row[1] == "pm_peak" and row[2] == 1
    # 9 minutes were added to 3 of the 4 pm-peak hours
    assert 4.0 < row[4] < 9.0


def test_duplicates_are_removed_exactly(con, built_fixture):
    raw = built_fixture["data_dir"] / "raw" / "trips"
    c = duckdb.connect()
    n_all, n_distinct = c.sql(f"""
        select count(*), (select count(*) from (select distinct * from read_parquet('{raw}/*.parquet')))
        from read_parquet('{raw}/*.parquet')""").fetchone()
    assert con.sql("select sum(n_duplicate) from intermediate.int_dq__monthly").fetchone()[0] == n_all - n_distinct


def test_dst_spanning_trip_is_corrected(con):
    assert con.sql("select sum(n_dst_corrected) from intermediate.int_dq__monthly").fetchone()[0] == 1


def test_every_trip_is_accounted_for(con, built_fixture):
    raw = built_fixture["data_dir"] / "raw" / "trips"
    mem = duckdb.connect()
    n_raw = mem.sql(f"select count(*) from read_parquet('{raw}/*.parquet')").fetchone()[0]
    n_rows, n_dup = con.sql("select sum(n_rows), sum(n_duplicate) from intermediate.int_dq__monthly").fetchone()
    n_agg = con.sql("select sum(n_requests) from marts.fct_zone_hour").fetchone()[0]
    assert n_rows == n_raw and n_agg == n_raw - n_dup


def test_decomposition_identity_holds(con):
    worst = con.sql("""select max(abs(excess_wait_min - mix_effect_min - performance_effect_min))
                       from reporting.rpt_zone_daypart_problems where mix_effect_min is not null""").fetchone()[0]
    assert worst < 1e-9


def test_snapshot_rebuild_matches_raw_build(built_fixture, tmp_path):
    """Building marts from the exported snapshot must give the same answer as from raw trips."""
    original = os.environ["DR_WAREHOUSE"]
    os.environ["DR_WAREHOUSE"] = str(tmp_path / "snap.duckdb")
    os.environ["DR_REFERENCE_DIR"] = str(built_fixture["data_dir"] / "snapshot" / "reference")
    try:
        pipeline.build(from_snapshot=True)
        q = "select review_for_date, priority_rank, location_id, daypart, priority_score from reporting.rpt_daily_priorities order by 1, 2"
        ca = duckdb.connect(original, read_only=True)
        cb = duckdb.connect(str(tmp_path / "snap.duckdb"), read_only=True)
        a, b = ca.sql(q).fetchall(), cb.sql(q).fetchall()
        ca.close()
        cb.close()
        assert a == b and len(a) > 0
    finally:
        os.environ["DR_WAREHOUSE"] = original
        os.environ["DR_REFERENCE_DIR"] = str(built_fixture["data_dir"] / "reference")


def test_histogram_quantiles_match_exact_quantiles(con):
    """p50/p90 rebuilt from the stored histogram must fall inside the histogram bins that hold the
    order statistics around the exact quantile. Added after the first version picked the wrong
    bin and returned negative medians (engineering log #8)."""
    import numpy as np

    edges = np.array([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 25, 30, 35, 40, 45.0])
    trips = con.sql("""
        select cast(date_trunc('hour', request_at) as date) as request_date, pu_location_id as location_id,
               h.daypart, wait_s / 60.0 as w
        from intermediate.int_trips__validated t join marts.dim_hour h on h.hour_of_day = hour(t.request_at)
        where is_valid_wait""").df()
    hist = con.sql("select request_date, location_id, daypart, wait_p50_min, wait_p90_min "
                   "from marts.fct_zone_daypart_daily").df().set_index(["request_date", "location_id", "daypart"])
    checked = 0
    for key, g in trips.groupby(["request_date", "location_id", "daypart"]):
        w = np.sort(g["w"].to_numpy())
        n = len(w)
        if n < 10:
            continue
        for q, col in ((0.5, "wait_p50_min"), (0.9, "wait_p90_min")):
            lo = w[max(int(np.floor(q * n)) - 1, 0)]
            hi = w[min(int(np.ceil(q * n)), n - 1)]
            lo_edge = edges[np.searchsorted(edges, lo, side="right") - 1]
            hi_edge = edges[min(np.searchsorted(edges, hi, side="right"), len(edges) - 1)]
            value = hist.loc[key, col]
            assert lo_edge - 1e-9 <= value <= hi_edge + 1e-9, (key, col, value, lo, hi)
            checked += 1
    assert checked > 200

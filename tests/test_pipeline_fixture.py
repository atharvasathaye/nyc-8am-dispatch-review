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

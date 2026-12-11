"""Controlled failures injected into an isolated pipeline build: incremental reprocessing,
idempotency, and data tests that must catch tampered aggregates."""
from __future__ import annotations

import hashlib
import json

import duckdb
import make_synthetic
import pandas as pd
import pytest

from dispatch_review import pipeline
from dispatch_review.ingest import manifest

pytestmark = pytest.mark.slow


@pytest.fixture
def small_build(isolated_env):
    info = make_synthetic.build(isolated_env, per_day=400)
    pipeline.dbt("seed")
    for m in pipeline.months_to_process(list(info["counts"])):
        pipeline.process_month(m)
    return isolated_env


def _month_totals(data_dir):
    con = duckdb.connect(str(data_dir / "warehouse" / "dispatch.duckdb"), read_only=True)
    out = dict(con.sql("select source_month, sum(n_requests) from intermediate.int_trips__zone_hour group by 1").fetchall())
    con.close()
    return out


def test_reprocessing_a_month_is_idempotent(small_build):
    before = _month_totals(small_build)
    pipeline.process_month("2026-02")
    pipeline.process_month("2026-02")
    assert _month_totals(small_build) == before


def test_nothing_to_do_when_checksums_match(small_build):
    assert pipeline.months_to_process(["2026-02", "2026-03"]) == []


def test_republished_month_replaces_only_that_month(small_build):
    before = _month_totals(small_build)
    path = small_build / "raw" / "trips" / "fhvhv_tripdata_2026-02.parquet"
    df = pd.read_parquet(path)
    df.iloc[: len(df) // 2].to_parquet(path, index=False)          # TLC republishes a smaller file
    man = manifest.load()
    man["files"]["trips/2026-02"]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest.save(man)
    assert pipeline.months_to_process(["2026-02", "2026-03"]) == ["2026-02"]
    pipeline.process_month("2026-02")
    after = _month_totals(small_build)
    assert after["2026-03"] == before["2026-03"]
    assert after["2026-02"] < before["2026-02"] * 0.6


def test_data_tests_catch_a_tampered_histogram(small_build):
    pipeline.build(from_snapshot=False)
    con = duckdb.connect(str(small_build / "warehouse" / "dispatch.duckdb"))
    con.sql("""update intermediate.int_trips__zone_hour set wait_bin_00 = wait_bin_00 + 5
               where rowid = (select min(rowid) from intermediate.int_trips__zone_hour)""")
    con.close()
    with pytest.raises(RuntimeError, match="dbt build"):
        pipeline.build(from_snapshot=False)


def test_data_tests_catch_lost_rows(small_build):
    """Dropping rows from the aggregate breaks reconciliation with the data-quality profile."""
    pipeline.build(from_snapshot=False)
    con = duckdb.connect(str(small_build / "warehouse" / "dispatch.duckdb"))
    con.sql("delete from intermediate.int_trips__zone_hour where pu_location_id = 7 and license_num = 'HV0005'")
    con.close()
    with pytest.raises(RuntimeError, match="dbt test"):
        pipeline.dbt("test", "--select", "assert_zone_hour_reconciles_to_dq")


def test_missing_reference_file_fails_loudly(small_build):
    (small_build / "reference" / "weather_hourly.csv").unlink()
    with pytest.raises(RuntimeError):
        pipeline.build(from_snapshot=False)


def test_manifest_failure_status_blocks_processing(small_build):
    man = manifest.load()
    man["files"]["trips/2026-03"]["status"] = "failed"
    man["files"]["trips/2026-03"]["sha256"] = "changed"
    manifest.save(man)
    assert pipeline.months_to_process(["2026-03"]) == []
    assert json.loads(manifest.path().read_text())["files"]["trips/2026-03"]["status"] == "failed"

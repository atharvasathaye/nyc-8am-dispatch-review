"""Pipeline orchestration with the slow or networked steps replaced: reference fetch, refresh
bookkeeping, trip samples, snapshot restore and the command line. The real steps are covered
end to end by the `built_fixture` tests and the full-run workflow."""
from __future__ import annotations

import json
from datetime import datetime

import duckdb
import pytest

from dispatch_review import pipeline
from dispatch_review.ingest import manifest, tlc
from dispatch_review.ingest.http import DownloadError


def _trips(path, rows):
    con = duckdb.connect()
    con.sql("create table t (request_datetime timestamp, on_scene_datetime timestamp, pickup_datetime timestamp)")
    con.executemany("insert into t values (?, ?, ?)", rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    con.sql(f"copy t to '{path}' (format parquet)")
    con.close()


def test_fetch_reference_calls_every_source(isolated_env, monkeypatch):
    calls = []
    monkeypatch.setattr(pipeline.tlc, "fetch_zones", lambda: calls.append("zones"))
    monkeypatch.setattr(pipeline.weather, "fetch_hourly", lambda a, b: calls.append(("hourly", a, b)))

    def station(a, b):
        raise DownloadError("down")
    monkeypatch.setattr(pipeline.weather, "fetch_station_daily", station)
    monkeypatch.setattr(pipeline.calendar, "build_holidays", lambda years: calls.append(("holidays", years)))
    import dispatch_review.ingest.geo as geo
    monkeypatch.setattr(geo, "shapefile_to_geojson", lambda *a: 263)
    pipeline.fetch_reference(["2025-12", "2026-01"])
    assert calls[0] == "zones"
    assert str(calls[1][1]) == "2025-11-24"  # a week before the first month
    assert calls[2] == ("holidays", [2025, 2026])


def test_fetch_reference_without_geo_extras(isolated_env, monkeypatch):
    monkeypatch.setattr(pipeline.tlc, "fetch_zones", lambda: None)
    monkeypatch.setattr(pipeline.weather, "fetch_hourly", lambda a, b: None)
    monkeypatch.setattr(pipeline.weather, "fetch_station_daily", lambda a, b: None)
    monkeypatch.setattr(pipeline.calendar, "build_holidays", lambda years: None)
    import dispatch_review.ingest.geo as geo

    def missing(*a):
        raise ImportError("no shapefile")
    monkeypatch.setattr(geo, "shapefile_to_geojson", missing)
    pipeline.fetch_reference(["2026-03"])  # logs a warning, does not raise


def test_refresh_records_each_month(isolated_env, monkeypatch):
    status = {"2026-03": "ok", "2026-04": "unchanged", "2026-05": "failed"}
    processed, sampled = [], []
    monkeypatch.setattr(pipeline, "fetch_reference", lambda months: None)
    monkeypatch.setattr(pipeline, "dbt", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "build", lambda from_snapshot: None)
    monkeypatch.setattr(pipeline, "export_snapshot", lambda: None)
    monkeypatch.setattr(pipeline, "months_to_process", lambda ms: [m for m in ms if m == "2026-03"])
    monkeypatch.setattr(pipeline, "process_month", processed.append)
    monkeypatch.setattr(pipeline, "write_trip_sample", sampled.append)

    def fetch(m):
        if status[m] == "ok":
            _trips(tlc.trip_path(m), [(datetime(2026, 3, 1, 8), None, datetime(2026, 3, 1, 8, 5))])
        return {"status": status[m]}
    monkeypatch.setattr(pipeline.tlc, "fetch_month", fetch)
    rep = pipeline.refresh(list(status), keep_raw=False)
    assert rep["months"]["2026-03"] == {"download": "ok", "processed": True}
    assert rep["months"]["2026-04"] == {"download": "unchanged", "processed": False}
    assert rep["months"]["2026-05"] == {"download": "failed"}
    assert rep["failed"] == ["2026-05"]
    assert processed == ["2026-03"] and sampled == ["2026-03"]
    assert not tlc.trip_path("2026-03").exists()  # raw file removed unless --keep-raw


def test_write_trip_sample_keeps_rule_failures(isolated_env):
    t = datetime(2026, 3, 1, 8)
    rows = [(t, None, datetime(2026, 3, 1, 8, 5)),            # fine
            (t, None, datetime(2026, 3, 1, 7, 50)),           # pickup before request
            (t, None, datetime(2026, 3, 1, 9, 0)),            # over 45 minutes
            (t, datetime(2026, 3, 1, 7, 0), datetime(2026, 3, 1, 8, 5))]  # on scene before request
    _trips(tlc.trip_path("2026-03"), rows)
    pipeline.write_trip_sample("2026-03", fraction=1.0)
    out = isolated_env / "snapshot" / "trip_samples"
    n = duckdb.sql(f"select count(*) from read_parquet('{out / 'rule_failures_2026-03.parquet'}')").fetchone()
    assert n == (3,)
    assert (out / "random_2026-03.parquet").exists()


def test_restore_without_snapshot_does_nothing(isolated_env, monkeypatch):
    monkeypatch.setattr(pipeline, "dbt", lambda *a, **k: pytest.fail("dbt should not run"))
    pipeline.restore_from_snapshot()


def test_restore_loads_tables_and_manifest(isolated_env, monkeypatch):
    monkeypatch.setattr(pipeline, "dbt", lambda *a, **k: None)
    snap = isolated_env / "snapshot"
    (snap / "zone_hour_pickups").mkdir(parents=True)
    duckdb.sql(f"copy (select '2026-03' as source_month, 1 as n) to '{snap / 'zone_hour_pickups' / '2026-03.parquet'}' (format parquet)")
    man = {"files": {"trips/2026-03": {"status": "ok", "sha256": "abc"},
                     "trips/2026-04": {"status": "failed"}, "zones/lookup": {"status": "ok"}}}
    (snap / "raw_manifest.json").write_text(json.dumps(man))
    pipeline.restore_from_snapshot()
    con = duckdb.connect(str(isolated_env / "warehouse" / "dispatch.duckdb"), read_only=True)
    assert con.sql("select n from intermediate.int_trips__zone_hour").fetchall() == [(1,)]
    con.close()
    assert pipeline.loaded_months() == {"2026-03": "abc"}
    assert manifest.load()["files"]["trips/2026-03"]["sha256"] == "abc"


@pytest.mark.parametrize("argv,expect,code", [
    (["build"], [("build", False)], 0),
    (["build", "--snapshot"], [("build", True)], 0),
    (["restore"], [("restore",)], 0),
    (["export"], [("export",)], 0),
])
def test_main_dispatches(isolated_env, monkeypatch, argv, expect, code):
    seen = []
    monkeypatch.setattr(pipeline, "build", lambda from_snapshot: seen.append(("build", from_snapshot)))
    monkeypatch.setattr(pipeline, "restore_from_snapshot", lambda: seen.append(("restore",)))
    monkeypatch.setattr(pipeline, "export_snapshot", lambda: seen.append(("export",)) or "snap")
    assert pipeline.main(argv) == code
    assert seen == expect


@pytest.mark.parametrize("failed,code", [([], 0), (["2026-03"], 3)])
def test_main_refresh_writes_report(isolated_env, monkeypatch, capsys, failed, code):
    monkeypatch.setattr(pipeline, "refresh", lambda months, keep_raw: {"months": {m: {} for m in months}, "failed": failed})
    assert pipeline.main(["refresh", "--months", "2026-03"]) == code
    rep = json.loads((isolated_env / "snapshot" / "refresh_report.json").read_text())
    assert list(rep["months"]) == ["2026-03"]


def test_dbt_failure_raises(isolated_env, monkeypatch):
    class R:
        returncode = 2
    monkeypatch.setattr(pipeline.subprocess, "run", lambda *a, **k: R())
    with pytest.raises(RuntimeError, match="exit code 2"):
        pipeline.dbt("run", vars_={"a": 1})

"""Pipeline orchestrator: ingest -> incremental dbt aggregation -> marts -> snapshot export.

Usage (see `python -m dispatch_review.pipeline --help`):
    refresh   download months, aggregate each one incrementally, build marts, export snapshot
    build     build marts and run tests (from raw files, or --snapshot)
    export    export the heavy aggregates + reference data to the snapshot folder
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import subprocess
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import duckdb

from . import config as cfg
from .ingest import calendar, manifest, tlc, weather
from .ingest.http import DownloadError

log = logging.getLogger("pipeline")
HEAVY_MODELS = ["int_trips__zone_hour", "int_trips__zone_hour_dropoffs", "int_dq__monthly",
                "int_trips__pickup_cohort", "int_trips__request_cohort_city"]
SNAPSHOT_TABLES = {"zone_hour_pickups": "int_trips__zone_hour",
                   "zone_hour_dropoffs": "int_trips__zone_hour_dropoffs",
                   "dq_monthly": "int_dq__monthly",
                   "pickup_cohort": "int_trips__pickup_cohort",
                   "request_cohort_city": "int_trips__request_cohort_city"}
TRIP_LEVEL = ["stg_tlc__hvfhv_trips", "int_trips__validated"]
LOADED = "_loaded_months.json"


def _env() -> dict:
    env = os.environ.copy()
    env.setdefault("DR_RAW_DIR", str(cfg.RAW_DIR))
    env.setdefault("DR_REFERENCE_DIR", str(cfg.REFERENCE_DIR))
    env.setdefault("DR_SNAPSHOT_DIR", str(cfg.SNAPSHOT_DIR))
    env.setdefault("DR_WAREHOUSE", str(cfg.WAREHOUSE_PATH))
    env.setdefault("DR_DUCKDB_TMP", str(cfg.WAREHOUSE_PATH.parent / "tmp"))
    env.setdefault("DBT_PROFILES_DIR", str(cfg.DBT_DIR))
    Path(env["DR_WAREHOUSE"]).parent.mkdir(parents=True, exist_ok=True)
    return env


def dbt(*args: str, vars_: dict | None = None) -> None:
    exe = Path(sys.executable).parent / "dbt"
    cmd = [str(exe) if exe.exists() else (shutil.which("dbt") or "dbt"), *args]
    if vars_:
        cmd += ["--vars", json.dumps(vars_)]
    log.info("$ %s", " ".join(cmd))
    t0 = time.time()
    res = subprocess.run(cmd, cwd=cfg.DBT_DIR, env=_env())
    log.info("dbt %s finished in %.0fs (exit %s)", args[0], time.time() - t0, res.returncode)
    if res.returncode != 0:
        raise RuntimeError(f"dbt {' '.join(args)} failed with exit code {res.returncode}")


def _loaded_path() -> Path:
    return Path(_env()["DR_WAREHOUSE"]).parent / LOADED


def loaded_months() -> dict:
    p = _loaded_path()
    return json.loads(p.read_text()) if p.exists() else {}


def months_to_process(months: list[str]) -> list[str]:
    """A month is (re)processed when its raw file is new or its checksum changed."""
    man, done = manifest.load()["files"], loaded_months()
    todo = []
    for m in months:
        entry = man.get(f"trips/{m}", {})
        if entry.get("status") not in {"ok", "unchanged"}:
            continue
        if m not in done or done[m] != entry.get("sha256"):
            todo.append(m)
    return todo


def process_month(month: str) -> None:
    dbt("run", "--select", *TRIP_LEVEL, *HEAVY_MODELS, vars_={"process_months": [month]})
    done = loaded_months()
    done[month] = manifest.load()["files"][f"trips/{month}"].get("sha256")
    _loaded_path().write_text(json.dumps(done, indent=2, sort_keys=True))


def fetch_reference(months: list[str]) -> None:
    first = date.fromisoformat(min(months) + "-01")
    last_month = date.fromisoformat(max(months) + "-01")
    last = (last_month.replace(day=28) + __import__("datetime").timedelta(days=4)).replace(day=1)
    # weather from a week before the first month, so early requests have coverage
    # (trips whose pickup falls in the first month can be requested the evening before it)
    w0, w1 = first - __import__("datetime").timedelta(days=7), min(last, date.today())
    tlc.fetch_zones()
    weather.fetch_hourly(w0, w1)
    try:
        weather.fetch_station_daily(w0, w1)
    except DownloadError as exc:  # cross-check source only; never blocks the pipeline
        log.warning("station weather unavailable: %s", exc)
    calendar.build_holidays(sorted({first.year, last.year}))
    try:
        from .ingest.geo import shapefile_to_geojson
        n = shapefile_to_geojson(cfg.REFERENCE_DIR / "taxi_zones.zip",
                                 cfg.REFERENCE_DIR / "taxi_zones.geojson",
                                 cfg.REFERENCE_DIR / "taxi_zone_centroids.csv")
        log.info("converted %s zone polygons", n)
    except ImportError:
        log.warning("geo extras not installed; centroids/geojson not rebuilt")


def refresh(months: list[str], keep_raw: bool) -> dict:
    months_out: dict[str, dict] = {}
    report: dict[str, Any] = {"started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "months": months_out}
    fetch_reference(months)
    dbt("seed")
    for m in months:
        entry = tlc.fetch_month(m)
        status = entry.get("status")
        report["months"][m] = {"download": status}
        if status not in {"ok", "unchanged"}:
            continue
        if m in months_to_process([m]):
            process_month(m)
            report["months"][m]["processed"] = True
        else:
            report["months"][m]["processed"] = False
        if m in cfg.settings().get("sample_months", []) and tlc.trip_path(m).exists():
            write_trip_sample(m)
        if not keep_raw:
            tlc.trip_path(m).unlink(missing_ok=True)
    build(from_snapshot=False)
    export_snapshot()
    report["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    report["failed"] = [m for m, r in report["months"].items() if r["download"] not in {"ok", "unchanged"}]
    return report


def write_trip_sample(month: str, fraction: float = 0.005) -> None:
    """A small, reproducible random sample of raw trips plus every record that fails a wait
    rule, so unexpected findings can be investigated at trip level without the full file."""
    out = Path(_env()["DR_SNAPSHOT_DIR"]) / "trip_samples"
    out.mkdir(parents=True, exist_ok=True)
    src = tlc.trip_path(month)
    con = duckdb.connect()
    con.sql(f"""copy (select * from read_parquet('{src}') using sample {fraction * 100}% (bernoulli, 42))
                to '{out / f"random_{month}.parquet"}' (format parquet, compression zstd)""")
    con.sql(f"""copy (
                  select * from read_parquet('{src}')
                  where pickup_datetime < request_datetime
                     or date_diff('minute', request_datetime, pickup_datetime) > 45
                     or (on_scene_datetime is not null and
                         (on_scene_datetime < request_datetime or on_scene_datetime > pickup_datetime))
                  using sample 20000 rows (reservoir, 42)
                ) to '{out / f"rule_failures_{month}.parquet"}' (format parquet, compression zstd)""")
    con.close()


def restore_from_snapshot() -> None:
    """Load a previous snapshot into the warehouse so a CI run only processes new months."""
    snap = Path(_env()["DR_SNAPSHOT_DIR"])
    if not (snap / "zone_hour_pickups").exists():
        log.info("no snapshot to restore")
        return
    dbt("seed")
    con = duckdb.connect(_env()["DR_WAREHOUSE"])
    con.sql("create schema if not exists intermediate")
    for name, rel in SNAPSHOT_TABLES.items():
        if not (snap / name).exists():
            continue
        con.sql(f"create or replace table intermediate.{rel} as "
                f"select * from read_parquet('{snap / name}/*.parquet')")
    con.close()
    prev = snap / "raw_manifest.json"
    if prev.exists():
        man = json.loads(prev.read_text())
        manifest.save(man)
        done = {k.split("/")[1]: v.get("sha256") for k, v in man["files"].items()
                if k.startswith("trips/") and v.get("status") in {"ok", "unchanged"}}
        _loaded_path().write_text(json.dumps(done, indent=2, sort_keys=True))
    log.info("restored snapshot from %s", snap)


def build(from_snapshot: bool) -> None:
    vars_ = {"use_snapshot": True} if from_snapshot else None
    dbt("seed", vars_=vars_)
    if from_snapshot:
        dbt("build", "--exclude", *TRIP_LEVEL, vars_=vars_)
    else:
        # heavy models were built month by month; only their tests run here
        dbt("build", "--exclude", *TRIP_LEVEL, *HEAVY_MODELS)
        log_dq_profile()
        dbt("test", "--select", *HEAVY_MODELS)


def log_dq_profile() -> None:
    """Print the month x company data-quality shares into the run log, so a failing DQ test
    can be diagnosed from the log alone (the warehouse itself stays on the runner)."""
    con = duckdb.connect(_env()["DR_WAREHOUSE"], read_only=True)
    try:
        rows = con.sql("""
            select source_month, license_num, n_rows,
                   round(100.0 * n_negative_wait / n_rows, 3)  as pct_negative,
                   round(100.0 * n_over_max_wait / n_rows, 3)  as pct_over_45m,
                   round(100.0 * n_duplicate / n_rows, 3)      as pct_duplicate,
                   round(100.0 * n_missing_on_scene / n_rows, 1) as pct_no_on_scene,
                   round(100.0 * n_valid_wait / n_rows, 2)     as pct_valid
            from intermediate.int_dq__monthly order by 1, 2""").fetchall()
    finally:
        con.close()
    log.info("DQ profile: month | licence | rows | %neg | %>45m | %dup | %no_on_scene | %valid")
    for r in rows:
        log.info("DQ %s", " | ".join(str(x) for x in r))


def export_snapshot(snapshot_dir: Path | None = None) -> Path:
    snap = Path(snapshot_dir or _env()["DR_SNAPSHOT_DIR"])
    con = duckdb.connect(_env()["DR_WAREHOUSE"], read_only=True)
    for name, model in SNAPSHOT_TABLES.items():
        rel = f"intermediate.{model}"
        out = snap / name
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)
        for (m,) in con.sql(f"select distinct source_month from {rel} order by 1").fetchall():
            con.sql(f"copy (select * from {rel} where source_month = '{m}') to "
                    f"'{out / (m + '.parquet')}' (format parquet, compression zstd)")
    con.close()
    ref_out = snap / "reference"
    ref_out.mkdir(parents=True, exist_ok=True)
    ref_dir = Path(_env()["DR_REFERENCE_DIR"])
    for f in ["taxi_zone_lookup.csv", "taxi_zone_centroids.csv", "taxi_zones.geojson",
              "weather_hourly.csv", "weather_station_daily.csv", "holidays.csv"]:
        if (ref_dir / f).exists():
            shutil.copy2(ref_dir / f, ref_out / f)
    man = manifest.path()
    if man.exists():
        shutil.copy2(man, snap / "raw_manifest.json")
    return snap


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(prog="dispatch_review.pipeline")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("refresh")
    r.add_argument("--months", nargs="*", default=None)
    r.add_argument("--keep-raw", action="store_true")
    b = sub.add_parser("build")
    b.add_argument("--snapshot", action="store_true", help="build marts from the committed snapshot")
    sub.add_parser("export")
    sub.add_parser("restore")
    args = ap.parse_args(argv)
    if args.cmd == "refresh":
        months = args.months or cfg.settings()["months"]
        report = refresh(months, keep_raw=args.keep_raw)
        out = Path(_env()["DR_SNAPSHOT_DIR"]) / "refresh_report.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2))
        print(json.dumps(report, indent=2))
        return 3 if report["failed"] else 0
    if args.cmd == "build":
        if args.snapshot:
            os.environ["DR_REFERENCE_DIR"] = str(Path(_env()["DR_SNAPSHOT_DIR"]) / "reference")
        build(from_snapshot=args.snapshot)
        return 0
    if args.cmd == "restore":
        restore_from_snapshot()
        return 0
    if args.cmd == "export":
        print(export_snapshot())
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())

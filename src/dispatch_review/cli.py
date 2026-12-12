"""One entry point for every step. Works the same in Windows PowerShell and Linux shells, and
with paths that contain spaces (every path goes through pathlib and argument lists).

    python -m dispatch_review.cli sample      # offline synthetic sample, no network
    python -m dispatch_review.cli demo        # sample + analysis + report, then the app command
    python -m dispatch_review.cli fetch       # download the real TLC months (network)
    python -m dispatch_review.cli validate    # schema contract + source ledger for downloaded files
    python -m dispatch_review.cli build       # dbt build (add --snapshot to build from the committed aggregates)
    python -m dispatch_review.cli replay      # late-pickup analysis and the weekly replay
    python -m dispatch_review.cli report      # reports/reliability.md and the one-page ops brief
    python -m dispatch_review.cli full        # real data end to end: refresh -> analysis -> report (network)
    python -m dispatch_review.cli test        # the test suite
    python -m dispatch_review.cli rerun --month 2026-03   # reprocess one month and compare its aggregates
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from . import config as cfg

ROOT = cfg.REPO_ROOT
SAMPLE_MONTHS = ("2025-11", "2025-12", "2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06")


def _point_env(data_dir: Path) -> None:
    os.environ["DR_DATA_DIR"] = str(data_dir)
    os.environ["DR_RAW_DIR"] = str(data_dir / "raw")
    os.environ["DR_REFERENCE_DIR"] = str(data_dir / "reference")
    os.environ["DR_SNAPSHOT_DIR"] = str(data_dir / "snapshot")
    os.environ["DR_WAREHOUSE"] = str(data_dir / "warehouse" / "dispatch.duckdb")
    os.environ["DR_DUCKDB_TMP"] = str(data_dir / "warehouse" / "tmp")
    os.environ.setdefault("DR_DUCKDB_MEMORY", "2GB")


def cmd_sample(a) -> int:
    from . import pipeline, sample

    d = Path(a.dir).resolve()
    info = sample.build(d, months=SAMPLE_MONTHS, per_day=a.per_day)
    _point_env(d)
    pipeline.dbt("seed")
    for m in pipeline.months_to_process(list(info["counts"])):
        pipeline.process_month(m)
    pipeline.build(from_snapshot=False)
    pipeline.export_snapshot()
    print(f"Synthetic sample (not NYC data): {sum(info['counts'].values()):,} trips in {d}")
    return 0


def cmd_replay(a) -> int:
    from .reliability import run

    args = []
    if a.snapshot:
        args += ["--snapshot", str(Path(a.snapshot).resolve())]
    if a.out:
        args += ["--out", str(Path(a.out).resolve())]
    return run.main(args)


def cmd_report(a) -> int:
    from .reliability import report

    args = ["--results", str(Path(a.results).resolve())] if a.results else []
    if a.out:
        args += ["--out", str(Path(a.out).resolve())]
    return report.main(args)


def cmd_demo(a) -> int:
    d = Path(a.dir).resolve()
    if not (d / "snapshot" / "pickup_cohort").exists():
        cmd_sample(argparse.Namespace(dir=str(d), per_day=a.per_day))
    rel = d / "reliability"
    if cmd_replay(argparse.Namespace(snapshot=str(d / "snapshot"), out=str(rel))) != 0:
        return 1
    cmd_report(argparse.Namespace(results=str(rel), out=str(d / "report")))
    app = ROOT / "app" / "streamlit_app.py"
    print("\nSynthetic demo ready. Open the app with:")
    print(f'  Linux/macOS:  DR_RELIABILITY_DIR="{rel}" streamlit run "{app}"')
    print(f'  PowerShell:   $env:DR_RELIABILITY_DIR="{rel}"; streamlit run "{app}"')
    if a.serve:
        env = {**os.environ, "DR_RELIABILITY_DIR": str(rel)}
        return subprocess.call([sys.executable, "-m", "streamlit", "run", str(app)], env=env)
    return 0


def cmd_fetch(a) -> int:
    from . import pipeline
    from .ingest import tlc

    months = a.months or cfg.settings()["months"]
    pipeline.fetch_reference(months)
    for m in months:
        print(m, tlc.fetch_month(m))
    return 0


def cmd_validate(a) -> int:
    from .ingest import contract, manifest

    raw = cfg.RAW_DIR
    files = sorted((raw / "trips").glob("fhvhv_tripdata_*.parquet"))
    bad = 0
    for f in files:
        r = contract.check_parquet(f)
        print(f.name, f"{r.rows:,} rows", "ok" if r.ok else
              f"FAILED missing={r.missing_required} type_changes={r.type_changes}")
        bad += not r.ok
    if not files:
        print(f"No raw trip files in {raw / 'trips'}. Run `fetch` first, or see docs/source_ledger.md "
              "for the files the published snapshot was built from.")
    m = manifest.load(raw) if raw.exists() else {}
    print(json.dumps({"files_checked": len(files), "failed": bad, "manifest_entries": len(m.get("files", {}))}))
    return 1 if bad else 0


def cmd_build(a) -> int:
    from . import pipeline

    return pipeline.main(["build"] + (["--snapshot"] if a.snapshot else []))


def cmd_full(a) -> int:
    """Download, validate and aggregate the real months, then run the analysis and the report.
    Needs network access to the TLC host and about 6 GB of free disk per month processed."""
    from . import pipeline

    rc = pipeline.main(["refresh"] + (["--months", *a.months] if a.months else []))
    if rc not in (0,):
        print(f"refresh exited {rc}; stopping before the analysis")
        return rc
    if cmd_replay(argparse.Namespace(snapshot=None, out=None)) != 0:
        return 1
    return cmd_report(argparse.Namespace(results=None, out=None))


def cmd_test(a) -> int:
    return subprocess.call([sys.executable, "-m", "pytest", "-q", *a.pytest_args], cwd=ROOT)


def cmd_rerun(a) -> int:
    from .reliability import rerun

    return rerun.main(["--month", a.month] + (["--keep"] if a.keep else []))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="dispatch_review.cli", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sample", help="build the offline synthetic sample")
    s.add_argument("--dir", default=str(ROOT / "data" / "sample"))
    s.add_argument("--per-day", type=int, default=500)
    s = sub.add_parser("demo", help="sample + analysis + report")
    s.add_argument("--dir", default=str(ROOT / "data" / "sample"))
    s.add_argument("--per-day", type=int, default=500)
    s.add_argument("--serve", action="store_true", help="start the app when done")
    s = sub.add_parser("fetch", help="download real months")
    s.add_argument("--months", nargs="*")
    sub.add_parser("validate", help="schema contract on downloaded files")
    s = sub.add_parser("build", help="dbt build")
    s.add_argument("--snapshot", action="store_true")
    s = sub.add_parser("replay", help="late-pickup analysis and weekly replay")
    s.add_argument("--snapshot")
    s.add_argument("--out")
    s = sub.add_parser("report", help="markdown report and ops brief")
    s.add_argument("--results")
    s.add_argument("--out")
    s = sub.add_parser("full", help="real data end to end (network)")
    s.add_argument("--months", nargs="*")
    s = sub.add_parser("test", help="run the tests")
    s.add_argument("pytest_args", nargs="*")
    s = sub.add_parser("rerun", help="reprocess one month and compare its aggregates")
    s.add_argument("--month", required=True)
    s.add_argument("--keep", action="store_true")
    a = ap.parse_args(argv)
    return globals()[f"cmd_{a.cmd}"](a)


if __name__ == "__main__":
    raise SystemExit(main())

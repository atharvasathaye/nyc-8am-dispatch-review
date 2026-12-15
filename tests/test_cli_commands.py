"""Every command-line subcommand, with the slow or networked steps replaced. Each test checks
the command calls the right step with the right arguments and passes its exit code through."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from dispatch_review import cli, pipeline, sample
from dispatch_review.ingest import contract, manifest, tlc
from dispatch_review.reliability import report as rreport
from dispatch_review.reliability import rerun as rrerun
from dispatch_review.reliability import run as rrun


@pytest.fixture
def steps(monkeypatch):
    seen: list = []
    monkeypatch.setattr(pipeline, "dbt", lambda *a, **k: seen.append(("dbt",) + a))
    monkeypatch.setattr(pipeline, "months_to_process", lambda ms: ms)
    monkeypatch.setattr(pipeline, "process_month", lambda m: seen.append(("process", m)))
    monkeypatch.setattr(pipeline, "build", lambda from_snapshot: seen.append(("build", from_snapshot)))
    monkeypatch.setattr(pipeline, "export_snapshot", lambda: seen.append(("export",)))
    monkeypatch.setattr(sample, "build", lambda d, months, per_day: {"counts": {"2025-11": per_day, "2025-12": per_day}})
    monkeypatch.setattr(rrun, "main", lambda args: seen.append(("replay", args)) or 0)
    monkeypatch.setattr(rreport, "main", lambda args: seen.append(("report", args)) or 0)
    return seen


def test_sample(isolated_env, steps, capsys):
    assert cli.main(["sample", "--dir", str(isolated_env / "s p"), "--per-day", "7"]) == 0
    assert ("process", "2025-11") in steps and ("build", False) in steps and ("export",) in steps
    assert "14 trips" in capsys.readouterr().out


def test_replay_and_report_pass_paths(isolated_env, steps):
    assert cli.main(["replay", "--snapshot", "snap", "--out", "out"]) == 0
    assert cli.main(["report", "--results", "res", "--out", "rep"]) == 0
    replay_args, report_args = steps[0][1], steps[1][1]
    assert replay_args[0] == "--snapshot" and replay_args[1].endswith("snap") and replay_args[3].endswith("out")
    assert report_args[0] == "--results" and report_args[3].endswith("rep")
    assert cli.main(["replay"]) == 0 and steps[-1] == ("replay", [])


def test_demo_builds_sample_when_missing(isolated_env, steps, capsys):
    assert cli.main(["demo", "--dir", str(isolated_env)]) == 0
    assert steps[0] == ("dbt", "seed")
    assert "Synthetic demo ready" in capsys.readouterr().out


def test_demo_serve_and_replay_failure(isolated_env, steps, monkeypatch):
    (isolated_env / "snapshot" / "pickup_cohort").mkdir(parents=True)
    calls = []
    monkeypatch.setattr(cli.subprocess, "call", lambda cmd, env=None: calls.append(cmd) or 0)
    assert cli.main(["demo", "--dir", str(isolated_env), "--serve"]) == 0
    assert calls and calls[0][2:4] == ["streamlit", "run"]
    assert not any(s[0] == "dbt" for s in steps)  # sample already there
    monkeypatch.setattr(rrun, "main", lambda args: 1)
    assert cli.main(["demo", "--dir", str(isolated_env)]) == 1


def test_fetch(isolated_env, monkeypatch, capsys):
    monkeypatch.setattr(pipeline, "fetch_reference", lambda months: None)
    monkeypatch.setattr(tlc, "fetch_month", lambda m: {"status": "ok"})
    assert cli.main(["fetch", "--months", "2026-03"]) == 0
    assert "2026-03 {'status': 'ok'}" in capsys.readouterr().out


def test_validate(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli.cfg, "RAW_DIR", tmp_path / "raw")
    assert cli.main(["validate"]) == 0
    out = capsys.readouterr().out
    assert "No raw trip files" in out and '"files_checked": 0' in out
    trips = tmp_path / "raw" / "trips"
    trips.mkdir(parents=True)
    for m in ("2026-03", "2026-04"):
        (trips / f"fhvhv_tripdata_{m}.parquet").write_bytes(b"")
    manifest.save({"files": {"trips/2026-03": {}}}, tmp_path / "raw")
    results = iter([SimpleNamespace(ok=True, rows=10, missing_required=[], type_changes={}),
                    SimpleNamespace(ok=False, rows=5, missing_required=["pickup_datetime"], type_changes={})])
    monkeypatch.setattr(contract, "check_parquet", lambda f: next(results))
    assert cli.main(["validate"]) == 1
    last = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert last == {"files_checked": 2, "failed": 1, "manifest_entries": 1}


def test_build(isolated_env, steps):
    assert cli.main(["build", "--snapshot"]) == 0
    assert ("build", True) in steps


@pytest.mark.parametrize("refresh_rc,replay_rc,expect", [(0, 0, 0), (3, 0, 3), (0, 1, 1)])
def test_full(isolated_env, steps, monkeypatch, refresh_rc, replay_rc, expect):
    monkeypatch.setattr(pipeline, "main", lambda argv: refresh_rc)
    monkeypatch.setattr(rrun, "main", lambda args: replay_rc)
    assert cli.main(["full", "--months", "2026-03"]) == expect


def test_test_and_rerun(monkeypatch):
    calls = []
    monkeypatch.setattr(cli.subprocess, "call", lambda cmd, cwd=None: calls.append(cmd) or 0)
    monkeypatch.setattr(rrerun, "main", lambda argv: calls.append(argv) or 0)
    assert cli.main(["test", "tests/x.py"]) == 0
    assert cli.main(["rerun", "--month", "2026-03", "--keep"]) == 0
    assert calls[0][-1] == "tests/x.py" and calls[1] == ["--month", "2026-03", "--keep"]

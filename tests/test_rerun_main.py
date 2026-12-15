"""The month rerun end to end on the synthetic data: the "download" copies the fixture's own raw
file, so reprocessing it must reproduce the published aggregate exactly, and a different file must not."""
from __future__ import annotations

import json
import shutil

import pyarrow.parquet as pq
import pytest

from dispatch_review.ingest import tlc
from dispatch_review.reliability import rerun

MONTH = "2026-03"


@pytest.fixture
def snap_copy(reliability_fixture, tmp_path, monkeypatch):
    snap = tmp_path / "snap shot"
    shutil.copytree(reliability_fixture["snapshot"], snap)
    monkeypatch.setenv("DR_SNAPSHOT_DIR", str(snap))
    return snap


def _fake_fetch(source, monkeypatch):
    real = tlc.fetch_month

    def copy(url, dest):
        shutil.copyfile(source, dest)
        return {"etag": "x"}
    monkeypatch.setattr(tlc, "fetch_month", lambda m: real(m, downloader=copy))


def test_rerun_reproduces_published_month(reliability_fixture, snap_copy, monkeypatch, capsys):
    raw = tlc.trip_path(MONTH, reliability_fixture["data_dir"] / "raw")
    _fake_fetch(raw, monkeypatch)
    assert rerun.main(["--month", MONTH]) == 0
    res = json.loads((snap_copy / "reruns" / f"{MONTH}.json").read_text())
    assert res["identical"] and res["download"]["status"] == "ok"
    assert res["totals_fresh"] == res["totals_published"]
    assert '"identical": true' in capsys.readouterr().out


def test_rerun_flags_a_changed_file(reliability_fixture, snap_copy, monkeypatch, tmp_path):
    raw = tlc.trip_path(MONTH, reliability_fixture["data_dir"] / "raw")
    t = pq.read_table(raw)
    edited = tmp_path / "edited.parquet"
    pq.write_table(t.slice(0, t.num_rows - 50), edited)   # 50 trips fewer
    _fake_fetch(edited, monkeypatch)
    assert rerun.main(["--month", MONTH, "--keep"]) == 4
    res = json.loads((snap_copy / "reruns" / f"{MONTH}.json").read_text())
    assert not res["identical"] and res["totals_published"]["rows"] - res["totals_fresh"]["rows"] == 50
    assert res["same_file_as_snapshot"] is False


def test_rerun_needs_the_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("DR_SNAPSHOT_DIR", str(tmp_path))
    with pytest.raises(SystemExit, match="restore the snapshot first"):
        rerun.main(["--month", MONTH])

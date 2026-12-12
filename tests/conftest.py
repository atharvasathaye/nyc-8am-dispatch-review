"""Shared fixtures. The `built_fixture` fixture builds the full dbt project on the SYNTHETIC
fixture once per test session (about 20 s)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parent / "fixtures"))
import make_synthetic  # noqa: E402

ENV_KEYS = ["DR_DATA_DIR", "DR_RAW_DIR", "DR_REFERENCE_DIR", "DR_SNAPSHOT_DIR", "DR_WAREHOUSE", "DR_DUCKDB_TMP"]


def point_env_at(data_dir: Path, warehouse: Path | None = None) -> None:
    os.environ["DR_DATA_DIR"] = str(data_dir)
    os.environ["DR_RAW_DIR"] = str(data_dir / "raw")
    os.environ["DR_REFERENCE_DIR"] = str(data_dir / "reference")
    os.environ["DR_SNAPSHOT_DIR"] = str(data_dir / "snapshot")
    os.environ["DR_WAREHOUSE"] = str(warehouse or data_dir / "warehouse" / "dispatch.duckdb")
    os.environ["DR_DUCKDB_TMP"] = str(data_dir / "warehouse" / "tmp")
    os.environ["DR_DUCKDB_MEMORY"] = "2GB"


@pytest.fixture
def isolated_env(tmp_path):
    saved = {k: os.environ.get(k) for k in ENV_KEYS}
    point_env_at(tmp_path)
    yield tmp_path
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


@pytest.fixture(scope="session")
def built_fixture(tmp_path_factory):
    from dispatch_review import pipeline

    data_dir = tmp_path_factory.mktemp("fixture")
    info = make_synthetic.build(data_dir, per_day=1500)
    saved = {k: os.environ.get(k) for k in ENV_KEYS}
    point_env_at(data_dir)
    pipeline.dbt("seed")
    for m in pipeline.months_to_process(list(info["counts"])):
        pipeline.process_month(m)
    pipeline.build(from_snapshot=False)
    pipeline.export_snapshot()
    yield {"data_dir": data_dir, "info": info, "warehouse": data_dir / "warehouse" / "dispatch.duckdb"}
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


@pytest.fixture
def con(built_fixture):
    c = duckdb.connect(str(built_fixture["warehouse"]), read_only=True)
    yield c
    c.close()


@pytest.fixture(scope="session")
def reliability_fixture(tmp_path_factory):
    """Eight synthetic months (long enough for the 8-week baselines, the replay and the 12-week
    holdout), aggregated by the real pipeline and analysed by the real reliability run."""
    from dispatch_review import pipeline
    from dispatch_review.reliability import run as rrun

    data_dir = tmp_path_factory.mktemp("reliability")
    months = ("2025-11", "2025-12", "2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06")
    info = make_synthetic.build(data_dir, months=months, per_day=500)
    saved = {k: os.environ.get(k) for k in ENV_KEYS}
    point_env_at(data_dir)
    try:
        pipeline.dbt("seed")
        for m in pipeline.months_to_process(list(info["counts"])):
            pipeline.process_month(m)
        pipeline.build(from_snapshot=False)
        pipeline.export_snapshot()
        out = data_dir / "reliability"
        assert rrun.main(["--snapshot", str(data_dir / "snapshot"), "--out", str(out)]) == 0
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    yield {"data_dir": data_dir, "snapshot": data_dir / "snapshot", "out": out, "info": info}

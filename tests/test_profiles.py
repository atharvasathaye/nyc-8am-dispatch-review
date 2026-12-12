"""Regression test for the first real-data run (engineering log #14)."""
from pathlib import Path

import yaml

PROFILES = Path(__file__).resolve().parents[1] / "dbt" / "profiles.yml"


def test_temp_directory_is_set_once_at_open():
    out = yaml.safe_load(PROFILES.read_text())["dispatch_review"]["outputs"]["dev"]
    # dbt-duckdb re-applies `settings` on every cursor; DuckDB refuses to move the temp
    # directory after it has spilled there, so it must be a connect-time config option.
    assert "temp_directory" not in out.get("settings", {})
    assert "temp_directory" in out["config_options"]

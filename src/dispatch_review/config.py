"""Paths and config loading. All paths can be overridden with environment variables."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml  # type: ignore[import-untyped]

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = REPO_ROOT / "config"
DBT_DIR = REPO_ROOT / "dbt"

# Data paths are resolved from the environment on every access (PEP 562), so tests and the
# CLI can point the whole project at another data folder without re-importing modules.
_PATHS = {
    "DATA_DIR": ("DR_DATA_DIR", lambda: REPO_ROOT / "data"),
    "RAW_DIR": ("DR_RAW_DIR", lambda: _get("DATA_DIR") / "raw"),
    "REFERENCE_DIR": ("DR_REFERENCE_DIR", lambda: _get("DATA_DIR") / "reference"),
    "SNAPSHOT_DIR": ("DR_SNAPSHOT_DIR", lambda: _get("DATA_DIR") / "snapshot"),
    "WAREHOUSE_PATH": ("DR_WAREHOUSE", lambda: _get("DATA_DIR") / "warehouse" / "dispatch.duckdb"),
    "EXPORT_DIR": ("DR_EXPORT_DIR", lambda: _get("DATA_DIR") / "exports"),
}


def _get(name: str) -> Path:
    env, default = _PATHS[name]
    return Path(os.environ[env]) if os.environ.get(env) else default()


def __getattr__(name: str) -> Path:
    if name in _PATHS:
        return _get(name)
    raise AttributeError(name)


@lru_cache
def load_yaml(name: str) -> dict:
    with open(CONFIG_DIR / name, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def sources() -> dict:
    return load_yaml("sources.yml")


def settings() -> dict:
    return load_yaml("settings.yml")


def schema_contract() -> dict:
    return load_yaml("schema_contract.yml")

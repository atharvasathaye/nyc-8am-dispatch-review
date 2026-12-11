"""Paths and config loading. All paths can be overridden with environment variables."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = REPO_ROOT / "config"
DATA_DIR = Path(os.environ.get("DR_DATA_DIR", REPO_ROOT / "data"))
RAW_DIR = Path(os.environ.get("DR_RAW_DIR", DATA_DIR / "raw"))
REFERENCE_DIR = Path(os.environ.get("DR_REFERENCE_DIR", DATA_DIR / "reference"))
SNAPSHOT_DIR = Path(os.environ.get("DR_SNAPSHOT_DIR", DATA_DIR / "snapshot"))
WAREHOUSE_PATH = Path(os.environ.get("DR_WAREHOUSE", DATA_DIR / "warehouse" / "dispatch.duckdb"))
EXPORT_DIR = Path(os.environ.get("DR_EXPORT_DIR", DATA_DIR / "exports"))
DBT_DIR = REPO_ROOT / "dbt"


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

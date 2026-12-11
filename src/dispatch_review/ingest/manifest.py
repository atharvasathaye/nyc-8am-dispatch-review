"""Load manifest: one record per raw file, the source of truth for incremental runs."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .. import config as cfg

MANIFEST = "_manifest.json"


def path(raw_dir: Path | None = None) -> Path:
    return (raw_dir or cfg.RAW_DIR) / MANIFEST


def load(raw_dir: Path | None = None) -> dict:
    p = path(raw_dir)
    if not p.exists():
        return {"files": {}}
    return json.loads(p.read_text())


def save(data: dict, raw_dir: Path | None = None) -> None:
    p = path(raw_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True))
    tmp.replace(p)


def record(data: dict, key: str, **fields) -> None:
    entry = data["files"].setdefault(key, {})
    entry.update(fields)
    entry["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

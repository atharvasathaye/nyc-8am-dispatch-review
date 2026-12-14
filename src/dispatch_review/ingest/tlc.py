"""Download and validate monthly HVFHV trip files plus the taxi zone reference data."""
from __future__ import annotations

import logging
from pathlib import Path

from .. import config as cfg
from ..config import sources
from . import manifest
from .contract import check_parquet
from .http import DownloadError, download, head, sha256_of

log = logging.getLogger(__name__)


def trip_path(month: str, raw_dir: Path | None = None) -> Path:
    return (raw_dir or cfg.RAW_DIR) / "trips" / f"fhvhv_tripdata_{month}.parquet"


def fetch_month(month: str, *, raw_dir: Path | None = None, force: bool = False,
                downloader=download) -> dict:
    """Fetch one month and record the outcome in the manifest.

    Outcomes: ok | unchanged | failed | contract_violation. A failure keeps the
    previous good file (if any) so downstream models still build on last-good data.
    """
    raw_dir = raw_dir or cfg.RAW_DIR
    url = sources()["tlc_hvfhv_trips"]["url_template"].format(month=month)
    dest = trip_path(month, raw_dir)
    man = manifest.load(raw_dir)
    key = f"trips/{month}"
    previous = man["files"].get(key, {})
    if dest.exists() and not force and previous.get("status") in {"ok", "unchanged"}:
        log.info("%s already present (sha %s), skipping", month, previous.get("sha256", "")[:12])
        return previous
    if not force and previous.get("status") in {"ok", "unchanged"} and previous.get("etag"):
        # cheap change detection: same ETag and size as last time -> nothing to download
        try:
            h = head(url)
        except DownloadError as exc:
            h = {}
            log.warning("HEAD failed for %s: %s", month, exc)
        if h.get("etag") == previous.get("etag") and h.get("bytes") == previous.get("bytes"):
            manifest.record(man, key, status="unchanged", checked_remote=True)
            manifest.save(man, raw_dir)
            log.info("%s unchanged at source (etag %s)", month, h.get("etag"))
            return man["files"][key]
    staging = dest.with_name(dest.name + ".new")
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        remote = downloader(url, staging) or {}
    except DownloadError as exc:
        status = "failed" if not dest.exists() else "failed_kept_previous"
        manifest.record(man, key, url=url, status=status, error=str(exc)[:300])
        manifest.save(man, raw_dir)
        log.error("refresh failed for %s: %s", month, exc)
        return man["files"][key]
    result = check_parquet(staging)
    digest = sha256_of(staging)
    if not result.ok:
        staging.unlink(missing_ok=True)
        manifest.record(man, key, url=url, status="contract_violation",
                        contract=result.summary(), schema_hash=result.schema_hash)
        manifest.save(man, raw_dir)
        log.error("contract violation for %s: %s", month, result.summary())
        return man["files"][key]
    status = "unchanged" if previous.get("sha256") == digest else "ok"
    staging.replace(dest)
    manifest.record(man, key, url=url, status=status, sha256=digest, rows=result.rows,
                    bytes=dest.stat().st_size, schema_hash=result.schema_hash,
                    etag=remote.get("etag") if isinstance(remote, dict) else None,
                    contract=result.summary(), unexpected_columns=result.unexpected,
                    missing_optional=result.missing_optional, path=str(dest.relative_to(raw_dir)))
    manifest.save(man, raw_dir)
    return man["files"][key]


def fetch_zones(reference_dir: Path | None = None) -> dict[str, dict]:
    reference_dir = reference_dir or cfg.REFERENCE_DIR
    src = sources()
    lookup = download(src["taxi_zone_lookup"]["url"], reference_dir / "taxi_zone_lookup.csv")
    shapes = download(src["taxi_zone_shapes"]["url"], reference_dir / "taxi_zones.zip")
    return {"lookup": lookup, "shapes": shapes}

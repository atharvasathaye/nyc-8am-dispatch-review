"""Ingestion guarantees, including controlled failures: schema drift, broken downloads and
refresh failures must never corrupt the last good data."""
from __future__ import annotations

import json

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import requests

from dispatch_review.ingest import contract, http, manifest, tlc


def _table(drop=(), rename=None, retype=None, extra=None):
    import make_synthetic
    cols = {f.name: f.type for f in make_synthetic.SCHEMA}
    data = {}
    for name, typ in cols.items():
        if name in drop:
            continue
        out = (rename or {}).get(name, name)
        typ = (retype or {}).get(name, typ)
        data[out] = pa.array([None], type=typ)
    for name, typ in (extra or {}).items():
        data[name] = pa.array([None], type=typ)
    return pa.table(data)


def test_contract_accepts_real_schema(tmp_path):
    p = tmp_path / "ok.parquet"
    pq.write_table(_table(), p)
    res = contract.check_parquet(p)
    assert res.ok and not res.unexpected and not res.missing_optional


def test_contract_allows_missing_optional_column(tmp_path):
    p = tmp_path / "pre2025.parquet"
    pq.write_table(_table(drop=["cbd_congestion_fee"]), p)
    res = contract.check_parquet(p)
    assert res.ok and res.missing_optional == ["cbd_congestion_fee"]


def test_contract_rejects_renamed_column(tmp_path):
    p = tmp_path / "renamed.parquet"
    pq.write_table(_table(rename={"PULocationID": "pu_location_id"}), p)
    res = contract.check_parquet(p)
    assert not res.ok and "PULocationID" in res.missing_required
    assert "pu_location_id" in res.unexpected


def test_contract_rejects_type_change(tmp_path):
    p = tmp_path / "retyped.parquet"
    pq.write_table(_table(retype={"request_datetime": pa.string()}), p)
    res = contract.check_parquet(p)
    assert not res.ok and res.type_changes == {"request_datetime": "timestamp->string"}


def test_contract_tolerates_int_to_float_widening(tmp_path):
    p = tmp_path / "widened.parquet"
    pq.write_table(_table(retype={"trip_time": pa.float64()}), p)
    assert contract.check_parquet(p).ok


def _good_downloader(table):
    def fake(url, dest):
        pq.write_table(table, dest)
        return {"etag": '"abc"', "bytes": dest.stat().st_size}
    return fake


def test_fetch_month_records_manifest(isolated_env):
    entry = tlc.fetch_month("2026-01", downloader=_good_downloader(_table()))
    assert entry["status"] == "ok" and entry["rows"] == 1 and len(entry["sha256"]) == 64
    assert tlc.trip_path("2026-01").exists()


def test_failed_refresh_keeps_previous_good_file(isolated_env):
    tlc.fetch_month("2026-01", downloader=_good_downloader(_table()))
    good = tlc.trip_path("2026-01").read_bytes()

    def broken(url, dest):
        raise http.DownloadError("connection reset")
    entry = tlc.fetch_month("2026-01", force=True, downloader=broken)
    assert entry["status"] == "failed_kept_previous"
    assert tlc.trip_path("2026-01").read_bytes() == good


def test_schema_violation_does_not_replace_good_file(isolated_env):
    tlc.fetch_month("2026-01", downloader=_good_downloader(_table()))
    good = tlc.trip_path("2026-01").read_bytes()
    entry = tlc.fetch_month("2026-01", force=True,
                            downloader=_good_downloader(_table(drop=["request_datetime"])))
    assert entry["status"] == "contract_violation"
    assert tlc.trip_path("2026-01").read_bytes() == good
    assert not list(tlc.trip_path("2026-01").parent.glob("*.new"))


def test_republished_month_is_detected_by_checksum(isolated_env):
    tlc.fetch_month("2026-01", downloader=_good_downloader(_table()))
    first = manifest.load()["files"]["trips/2026-01"]["sha256"]
    bigger = pa.concat_tables([_table(), _table()])
    entry = tlc.fetch_month("2026-01", force=True, downloader=_good_downloader(bigger))
    assert entry["status"] == "ok" and entry["sha256"] != first and entry["rows"] == 2


class _FakeResp:
    def __init__(self, chunks, length, status=200):
        self.chunks, self.headers, self.status_code = chunks, {"Content-Length": str(length)}, status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))

    def iter_content(self, chunk_size):
        yield from self.chunks


def test_truncated_download_leaves_no_partial_file(tmp_path, monkeypatch):
    class Sess:
        def get(self, *a, **k):
            return _FakeResp([b"x" * 10], length=100)  # server promised 100 bytes, sent 10
    monkeypatch.setattr(http.time, "sleep", lambda s: None)
    dest = tmp_path / "f.parquet"
    with pytest.raises(http.DownloadError):
        http.download("https://example.invalid/f", dest, session=Sess(), retries=2)
    assert not dest.exists() and not dest.with_suffix(".parquet.part").exists()


def test_404_is_not_retried(tmp_path, monkeypatch):
    calls = []

    class Sess:
        def get(self, *a, **k):
            calls.append(1)
            return _FakeResp([], length=0, status=404)
    with pytest.raises(http.DownloadError, match="404"):
        http.download("https://example.invalid/missing", tmp_path / "m", session=Sess(), retries=4)
    assert len(calls) == 1


def test_manifest_write_is_atomic(isolated_env):
    data = {"files": {"trips/2026-01": {"status": "ok"}}}
    manifest.save(data)
    assert json.loads(manifest.path().read_text()) == data
    assert not manifest.path().with_suffix(".tmp").exists()

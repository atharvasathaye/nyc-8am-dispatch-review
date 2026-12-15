"""Download helpers and month refresh paths that need a network, with the network replaced:
a retry after a dropped connection, HEAD-based change detection, JSON retries, and the zone files."""
from __future__ import annotations

import pyarrow as pa
import pytest
import requests
from test_contract_and_ingest import _FakeResp, _good_downloader, _table

from dispatch_review.ingest import http, manifest, tlc


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(http.time, "sleep", lambda s: None)


def test_download_retries_after_a_dropped_connection(tmp_path):
    calls = []

    class Sess:
        def get(self, *a, **k):
            calls.append(1)
            if len(calls) == 1:
                raise requests.ConnectionError("reset")
            r = _FakeResp([b"ab", b"cd"], length=4)
            r.headers["ETag"] = '"e1"'
            return r
    out = http.download("https://example.invalid/f", tmp_path / "f.bin", session=Sess())
    assert out["bytes"] == 4 and out["etag"] == '"e1"' and (tmp_path / "f.bin").read_bytes() == b"abcd"
    assert len(calls) == 2


def test_head(monkeypatch):
    resp = _FakeResp([], length=123)
    resp.headers.update({"ETag": '"x"', "Last-Modified": "Mon"})
    monkeypatch.setattr(http.requests, "head", lambda *a, **k: resp)
    assert http.head("https://example.invalid") == {"etag": '"x"', "bytes": 123, "last_modified": "Mon"}
    monkeypatch.setattr(http.requests, "head", lambda *a, **k: _FakeResp([], 0, status=503))
    with pytest.raises(http.DownloadError, match="503"):
        http.head("https://example.invalid")


def test_get_json(monkeypatch):
    answers = [requests.Timeout("slow"), ValueError("not json"), {"ok": 1}]

    def get(*a, **k):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return type("R", (), {"raise_for_status": lambda self: None, "json": lambda self: a})()
    monkeypatch.setattr(http.requests, "get", get)
    assert http.get_json("https://example.invalid", {}) == {"ok": 1}
    monkeypatch.setattr(http.requests, "get", lambda *a, **k: (_ for _ in ()).throw(requests.ConnectionError("x")))
    with pytest.raises(http.DownloadError, match="giving up"):
        http.get_json("https://example.invalid", {}, retries=2)


def test_present_month_is_not_downloaded_again(isolated_env):
    tlc.fetch_month("2026-01", downloader=_good_downloader(_table()))

    def never(url, dest):
        raise AssertionError("should not download")
    assert tlc.fetch_month("2026-01", downloader=never)["status"] == "ok"


def test_unchanged_etag_skips_the_download(isolated_env, monkeypatch):
    tlc.fetch_month("2026-01", downloader=_good_downloader(_table()))
    entry = manifest.load()["files"]["trips/2026-01"]
    tlc.trip_path("2026-01").unlink()   # the file is gone, but the source says nothing changed
    monkeypatch.setattr(tlc, "head", lambda url: {"etag": entry["etag"], "bytes": entry["bytes"]})
    assert tlc.fetch_month("2026-01")["status"] == "unchanged"
    assert manifest.load()["files"]["trips/2026-01"]["checked_remote"] is True


def test_failed_head_falls_back_to_downloading(isolated_env, monkeypatch):
    tlc.fetch_month("2026-01", downloader=_good_downloader(_table()))
    tlc.trip_path("2026-01").unlink()

    def fail(url):
        raise http.DownloadError("timeout")
    monkeypatch.setattr(tlc, "head", fail)
    bigger = pa.concat_tables([_table(), _table()])
    entry = tlc.fetch_month("2026-01", downloader=_good_downloader(bigger))
    assert entry["status"] == "ok" and entry["rows"] == 2


def test_fetch_zones(tmp_path, monkeypatch):
    got = []
    monkeypatch.setattr(tlc, "download", lambda url, dest: got.append(dest.name) or {"path": dest})
    out = tlc.fetch_zones(tmp_path)
    assert set(out) == {"lookup", "shapes"} and got == ["taxi_zone_lookup.csv", "taxi_zones.zip"]


def test_unreadable_parquet_is_a_contract_violation(isolated_env):
    def junk(url, dest):
        dest.write_bytes(b"not parquet")
    entry = tlc.fetch_month("2026-02", downloader=junk)
    assert entry["status"] == "contract_violation"
    assert not tlc.trip_path("2026-02").exists()
    assert "not a readable parquet file" in entry["contract"]

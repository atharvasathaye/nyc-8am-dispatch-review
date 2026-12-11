"""Small, dependency-light HTTP helpers with retries, atomic writes and checksums."""
from __future__ import annotations

import hashlib
import logging
import time
from pathlib import Path

import requests

log = logging.getLogger(__name__)
USER_AGENT = "dispatch-review-pipeline/0.1 (portfolio project; github)"


class DownloadError(RuntimeError):
    """Raised when a source cannot be fetched after all retries."""


def sha256_of(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while block := fh.read(chunk):
            h.update(block)
    return h.hexdigest()


def head(url: str, timeout: float = 30.0) -> dict:
    try:
        resp = requests.head(url, timeout=timeout, allow_redirects=True,
                             headers={"User-Agent": USER_AGENT})
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise DownloadError(str(exc)) from exc
    return {"etag": resp.headers.get("ETag"), "bytes": int(resp.headers.get("Content-Length", 0)) or None,
            "last_modified": resp.headers.get("Last-Modified")}


def download(url: str, dest: Path, *, retries: int = 4, backoff: float = 2.0,
             timeout: float = 120.0, session: requests.Session | None = None) -> dict:
    """Stream `url` to `dest` atomically (write to .part, then rename).

    A failed or interrupted download never leaves a partial file at `dest`,
    so the previous good copy (if any) stays in place: that is the
    refresh-failure guarantee the rest of the pipeline relies on.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    sess = session or requests.Session()
    last_exc: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            with sess.get(url, stream=True, timeout=timeout,
                          headers={"User-Agent": USER_AGENT}) as resp:
                if resp.status_code == 404:
                    raise DownloadError(f"404 Not Found: {url}")
                resp.raise_for_status()
                expected = int(resp.headers.get("Content-Length", 0)) or None
                etag = resp.headers.get("ETag")
                written = 0
                with open(tmp, "wb") as fh:
                    for block in resp.iter_content(chunk_size=1 << 20):
                        fh.write(block)
                        written += len(block)
            if expected is not None and written != expected:
                raise DownloadError(f"truncated download {written}/{expected} bytes: {url}")
            tmp.replace(dest)
            return {"path": dest, "etag": etag, "bytes": written}
        except DownloadError as exc:
            tmp.unlink(missing_ok=True)
            if "404" in str(exc):
                raise
            last_exc = exc
        except requests.RequestException as exc:
            tmp.unlink(missing_ok=True)
            last_exc = exc
        wait = backoff ** attempt
        log.warning("download failed (%s/%s) for %s: %s; retrying in %.0fs",
                    attempt, retries, url, last_exc, wait)
        time.sleep(wait)
    raise DownloadError(f"giving up on {url}: {last_exc}")


def get_json(url: str, params: dict, *, retries: int = 4, backoff: float = 2.0,
             timeout: float = 60.0) -> dict:
    last_exc: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.get(url, params=params, timeout=timeout,
                                headers={"User-Agent": USER_AGENT})
            resp.raise_for_status()
            return resp.json()
        except (requests.RequestException, ValueError) as exc:
            last_exc = exc
            time.sleep(backoff ** attempt)
    raise DownloadError(f"giving up on {url}: {last_exc}")

"""Reprocess one month from a fresh download in a throwaway warehouse and compare its
pickup-cohort aggregate, key by key, with the published snapshot. Writes
<snapshot>/reruns/<month>.json. Needs network access to the TLC files (runs in Actions)."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import duckdb

from .. import config as cfg

KEY = ["source_month", "pickup_hour", "pu_location_id", "license_num"]
MEASURES = ["n_rows", "n_duplicate", "n_missing_pickup", "n_missing_request", "n_unknown_zone",
            "n_dst_ambiguous", "n_negative_wait", "n_included", "n_late", "n_wait_exactly_600",
            "sum_wait_s", "n_wait_over_60m", "n_wait_over_120m"]


def compare(fresh: str, published: str, con: duckdb.DuckDBPyConnection) -> dict:
    on = " and ".join(f"a.{k} is not distinct from b.{k}" for k in KEY)
    diffs = ", ".join(f"max(abs(coalesce(a.{m},0) - coalesce(b.{m},0))) as {m}" for m in MEASURES)
    row = con.sql(f"""select count(*) filter (where a.n_rows is null) as only_published,
                             count(*) filter (where b.n_rows is null) as only_fresh,
                             count(*) as keys, {diffs}
                      from ({fresh}) a full outer join ({published}) b on {on}""").fetchone()
    names = ["only_published", "only_fresh", "keys"] + [f"max_abs_diff_{m}" for m in MEASURES]
    out: dict[str, Any] = dict(zip(names, [int(x) if x is not None else 0 for x in (row or ())]))
    def tot(s: str) -> tuple:
        # coalesce so an empty month reports zeros instead of failing on NULL sums
        return con.sql(f"select coalesce(sum(n_rows), 0), coalesce(sum(n_included), 0), coalesce(sum(n_late), 0) "
                       f"from ({s})").fetchone() or (0, 0, 0)
    out["totals_fresh"] = dict(zip(["rows", "included", "late"], map(int, tot(fresh))))
    out["totals_published"] = dict(zip(["rows", "included", "late"], map(int, tot(published))))
    out["identical"] = (out["only_published"] == out["only_fresh"] == 0
                        and all(out[f"max_abs_diff_{m}"] == 0 for m in MEASURES))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="dispatch_review.reliability.rerun")
    ap.add_argument("--month", required=True)
    ap.add_argument("--keep", action="store_true", help="keep the throwaway folder")
    a = ap.parse_args(argv)
    snap = Path(cfg.SNAPSHOT_DIR).resolve()
    published_file = snap / "pickup_cohort" / f"{a.month}.parquet"
    if not published_file.exists():
        raise SystemExit(f"{published_file} not found: restore the snapshot first")
    work = Path(tempfile.mkdtemp(prefix=f"rerun {a.month} "))   # a space on purpose: paths with spaces must work
    saved = {k: os.environ.get(k) for k in ("DR_DATA_DIR", "DR_RAW_DIR", "DR_REFERENCE_DIR", "DR_WAREHOUSE", "DR_DUCKDB_TMP")}
    try:
        os.environ.update({"DR_DATA_DIR": str(work), "DR_RAW_DIR": str(work / "raw"),
                           "DR_REFERENCE_DIR": str(work / "reference"),
                           "DR_WAREHOUSE": str(work / "warehouse" / "rerun.duckdb"),
                           "DR_DUCKDB_TMP": str(work / "warehouse" / "tmp")})
        shutil.copytree(snap / "reference", work / "reference")
        from .. import pipeline
        from ..ingest import tlc

        entry = tlc.fetch_month(a.month)
        pipeline.dbt("seed")
        pipeline.process_month(a.month)
        con = duckdb.connect(os.environ["DR_WAREHOUSE"], read_only=True)
        res = compare(f"select * from intermediate.int_trips__pickup_cohort where source_month = '{a.month}'",
                      f"select * from read_parquet('{published_file.as_posix()}')", con)
        con.close()
        man = json.loads((snap / "raw_manifest.json").read_text()).get("files", {}).get(f"trips/{a.month}", {})
        res.update({"month": a.month, "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "download": {k: entry.get(k) for k in ("status", "rows", "sha256")},
                    "same_file_as_snapshot": entry.get("sha256") == man.get("sha256")})
        out = snap / "reruns" / f"{a.month}.json"
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps(res, indent=2))
        print(json.dumps(res, indent=2))
        return 0 if res["identical"] else 4
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        if not a.keep:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())

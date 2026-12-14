"""Independent cross-check of the zone-week decomposition on the real aggregates.

The pandas path (weekly.candidates -> decompose) and this DuckDB SQL path share no code: the SQL
builds its own weeks, baselines, common support and sums straight from the snapshot parquet.
`compare` reports the largest absolute disagreement for each quantity."""
from __future__ import annotations

import duckdb
import pandas as pd

from . import contract as C
from .data import source_sql


def sql_decomposition(src: str | None = None, con: duckdb.DuckDBPyConnection | None = None) -> pd.DataFrame:
    src = src or source_sql()
    con = con or duckdb.connect()
    return con.sql(f"""
        with c as (
            select cast(date_trunc('week', pickup_hour) as date) as week, pu_location_id as zone,
                   {C.TIME_BAND_SQL} as band, license_num as provider,
                   sum(n_included)::double as n, sum(n_late)::double as late
            from {src}
            where pickup_hour is not null and pu_location_id between 1 and 263
            group by all having sum(n_included) > 0
        ),
        weeks as (select distinct week from c),
        pairs as (
            select w.week, k.zone, k.band, k.provider,
                   coalesce(sum(c.n)    filter (where c.week < w.week), 0) as n0,
                   coalesce(sum(c.late) filter (where c.week < w.week), 0) as l0,
                   coalesce(sum(c.n)    filter (where c.week = w.week), 0) as n1,
                   coalesce(sum(c.late) filter (where c.week = w.week), 0) as l1
            from weeks w
            join c on c.week between w.week - interval {C.WEEKLY_BASELINE_WEEKS} week and w.week
            join (select distinct zone, band, provider from c) k
              on k.zone = c.zone and k.band = c.band and k.provider = c.provider
            group by all
        ),
        tot as (
            select week, zone, sum(n0) n0, sum(l0) l0, sum(n1) n1, sum(l1) l1,
                   sum(n0) filter (where n0 > 0 and n1 > 0) cn0,
                   sum(n1) filter (where n0 > 0 and n1 > 0) cn1
            from pairs group by all
        )
        select p.week, p.zone,
               any_value(t.l1 / t.n1 - t.l0 / t.n0) as raw_change,
               sum((p.n1 / t.cn1 - p.n0 / t.cn0) * (p.l1 / p.n1 + p.l0 / p.n0) / 2) as mix,
               sum((p.l1 / p.n1 - p.l0 / p.n0) * (p.n1 / t.cn1 + p.n0 / t.cn0) / 2) as within
        from pairs p join tot t using (week, zone)
        where p.n0 > 0 and p.n1 > 0 and t.n0 > 0 and t.n1 > 0
        group by all
    """).df()


def compare(candidates: pd.DataFrame, sql: pd.DataFrame) -> dict:
    a = candidates[["week", "zone", "raw_change", "mix", "within", "n_common_cells", "eligible"]].copy()
    a["week"] = pd.to_datetime(a["week"])
    b = sql.copy()
    b["week"] = pd.to_datetime(b["week"])
    m = a.merge(b, on=["week", "zone"], suffixes=("_pd", "_sql"), how="inner")
    gone = a.merge(b[["week", "zone"]], on=["week", "zone"], how="left", indicator=True)
    gone = gone[gone["_merge"] == "left_only"]
    # the SQL keeps only zone-weeks with at least one cell present in both periods; any other
    # unmatched row would be a real disagreement
    out: dict[str, float] = {"rows_compared": int(len(m)), "rows_pandas": int(len(a)),
           "rows_without_common_support": int((gone["n_common_cells"] == 0).sum()),
           "rows_unexplained": int((gone["n_common_cells"] > 0).sum()),
           "eligible_rows_not_compared": int(gone["eligible"].sum())}
    for k in ("raw_change", "mix", "within"):
        out[f"max_abs_diff_{k}"] = float((m[f"{k}_pd"] - m[f"{k}_sql"]).abs().max())
    return out

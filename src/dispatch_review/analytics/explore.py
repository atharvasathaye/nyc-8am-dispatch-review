"""Descriptive analysis of pickup delays: the facts the case study and app are built on.

    python -m dispatch_review.analytics.explore --out reports/results/explore.json

Every table is computed from the marts with SQL, so each number in the docs traces back to
one query here.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from .. import config as cfg
from . import panel


def _q(con, sql: str) -> list[dict]:
    return json.loads(con.sql(sql).df().to_json(orient="records", date_format="iso", double_precision=4))


def city_decomposition(con, by: str = "month") -> list[dict]:
    """Shift-share of the city-wide mean wait, each period against the first period.

    Components are zone x hour x company x WAV request. mix = sum (s1 - s0) * m0,
    performance = sum s1 * (m1 - m0); components missing from the first period use the
    first period's city mean as m0 (so new components count as mix)."""
    unit = "date_trunc('month', request_date)" if by == "month" else "date_trunc('week', request_date)"
    df = con.sql(f"""
        select {unit} as period, location_id, hour_of_day, license_num, is_wav_request,
               sum(n_valid_wait) as n, sum(sum_wait_s) / 60.0 as s
        from marts.fct_zone_hour group by all""").df()
    df["period"] = pd.to_datetime(df["period"])
    periods = sorted(df["period"].unique())
    key = ["location_id", "hour_of_day", "license_num", "is_wav_request"]
    first = df[df["period"] == periods[0]].set_index(key)
    m0_city = first["s"].sum() / first["n"].sum()
    s0 = first["n"] / first["n"].sum()
    m0 = (first["s"] / first["n"].where(first["n"] > 0)).fillna(m0_city)
    out = []
    for p in periods:
        cur = df[df["period"] == p].set_index(key)
        s1 = cur["n"] / cur["n"].sum()
        m1 = cur["s"] / cur["n"].where(cur["n"] > 0)
        idx = s0.index.union(s1.index)
        s0a, s1a = s0.reindex(idx, fill_value=0), s1.reindex(idx, fill_value=0)
        m0a = m0.reindex(idx).fillna(m0_city)
        m1a = m1.reindex(idx).fillna(m0a)
        city = cur["s"].sum() / cur["n"].sum()
        out.append({"period": str(pd.Timestamp(p).date()), "mean_wait_min": city,
                    "change_vs_first_min": city - m0_city,
                    "mix_effect_min": float(((s1a - s0a) * m0a).sum()),
                    "performance_effect_min": float((s1a * (m1a - m0a)).sum()),
                    "valid_waits": float(cur["n"].sum())})
    return out


def run(out: Path) -> dict:
    con = panel.connect()
    r: dict = {}
    r["monthly"] = _q(con, """
        select date_trunc('month', request_date) as month, sum(n_requests) as requests,
               sum(n_valid_wait) as valid_waits, sum(n_valid_wait) / sum(n_requests) as valid_share,
               sum(sum_wait_s) / sum(n_valid_wait) / 60 as mean_wait_min,
               sum(n_long_wait) / sum(n_valid_wait) as long_wait_share
        from marts.fct_zone_hour group by 1 order by 1""")
    r["hour_by_weekday"] = _q(con, """
        select dayofweek(request_date) as day_of_week, hour_of_day,
               sum(n_requests) / count(distinct request_date) as requests_per_day,
               sum(sum_wait_s) / sum(n_valid_wait) / 60 as mean_wait_min,
               sum(n_long_wait) / sum(n_valid_wait) as long_wait_share
        from marts.fct_zone_hour group by all order by 1, 2""")
    r["daypart"] = _q(con, """
        select daypart, sum(n_requests) as requests, sum(sum_wait_s) / sum(n_valid_wait) / 60 as mean_wait_min,
               sum(n_long_wait) / sum(n_valid_wait) as long_wait_share
        from marts.fct_zone_hour join marts.dim_hour using (hour_of_day) group by 1 order by 3 desc""")
    r["borough"] = _q(con, """
        select z.borough, sum(n_requests) as requests, sum(sum_wait_s) / sum(n_valid_wait) / 60 as mean_wait_min,
               sum(n_long_wait) / sum(n_valid_wait) as long_wait_share
        from marts.fct_zone_hour f join marts.dim_zone z using (location_id) group by 1 order by 3 desc""")
    r["worst_zones"] = _q(con, """
        select z.location_id, z.zone_name, z.borough, sum(n_requests) as requests,
               sum(sum_wait_s) / sum(n_valid_wait) / 60 as mean_wait_min,
               sum(n_long_wait) / sum(n_valid_wait) as long_wait_share
        from marts.fct_zone_hour f join marts.dim_zone z using (location_id)
        where not z.is_unknown group by all having sum(n_valid_wait) >= 5000 order by 5 desc limit 15""")
    r["company"] = _q(con, """
        select c.company_name, sum(n_requests) as requests, sum(sum_wait_s) / sum(n_valid_wait) / 60 as mean_wait_min,
               sum(n_long_wait) / sum(n_valid_wait) as long_wait_share,
               sum(n_on_scene) / sum(n_valid_wait) as on_scene_coverage,
               sum(sum_dispatch_s) / nullif(sum(n_on_scene), 0) / 60 as dispatch_mean_min,
               sum(sum_boarding_s) / nullif(sum(n_on_scene), 0) / 60 as boarding_mean_min
        from marts.fct_zone_hour f join marts.dim_company c using (license_num) group by 1 order by 2 desc""")
    r["wav"] = _q(con, """
        select is_wav_request, sum(n_requests) as requests, sum(sum_wait_s) / sum(n_valid_wait) / 60 as mean_wait_min,
               sum(n_long_wait) / sum(n_valid_wait) as long_wait_share
        from marts.fct_zone_hour group by 1 order by 1""")
    r["airport"] = _q(con, """
        select z.is_airport, sum(n_requests) as requests, sum(sum_wait_s) / sum(n_valid_wait) / 60 as mean_wait_min
        from marts.fct_zone_hour f join marts.dim_zone z using (location_id) group by 1 order by 1""")
    # weather: compare wet and dry hours within the same zone x hour-of-day x weekday cell
    r["weather_matched"] = _q(con, """
        with h as (
            select f.location_id, f.hour_of_day, dayofweek(f.request_date) as dow, w.is_wet_hour,
                   sum(f.n_valid_wait) as n, sum(f.sum_wait_s) / 60 as s, sum(f.n_requests) as req,
                   count(distinct f.request_hour) as hours
            from marts.fct_zone_hour f join marts.fct_weather_hourly w on w.weather_hour_local = f.request_hour
            group by all
        ), p as (
            select location_id, hour_of_day, dow,
                   sum(s) filter (where is_wet_hour) / sum(n) filter (where is_wet_hour) as wet_mean,
                   sum(s) filter (where not is_wet_hour) / sum(n) filter (where not is_wet_hour) as dry_mean,
                   sum(req) filter (where is_wet_hour) / sum(hours) filter (where is_wet_hour) as wet_req_per_hour,
                   sum(req) filter (where not is_wet_hour) / sum(hours) filter (where not is_wet_hour) as dry_req_per_hour,
                   sum(n) filter (where is_wet_hour) as wet_n
            from h group by all
        )
        select count(*) as matched_cells, sum(wet_n) as wet_trips,
               sum(wet_n * (wet_mean - dry_mean)) / sum(wet_n) as wet_minus_dry_wait_min,
               sum(wet_n * (wet_req_per_hour / dry_req_per_hour - 1)) / sum(wet_n) as wet_demand_change_pct
        from p where wet_mean is not null and dry_mean is not null""")
    r["holiday"] = _q(con, """
        select d.day_type, count(distinct f.request_date) as days, sum(n_requests) / count(distinct f.request_date) as requests_per_day,
               sum(sum_wait_s) / sum(n_valid_wait) / 60 as mean_wait_min
        from marts.fct_zone_hour f join marts.dim_date d on d.date_day = f.request_date group by 1 order by 1""")
    r["supply_vs_wait"] = _q(con, """
        select ntile_band, avg(supply_ratio) as supply_ratio, sum(n_valid_wait * wait_mean_min) / sum(n_valid_wait) as mean_wait_min,
               count(*) as cells
        from (select *, ntile(10) over (order by supply_ratio) as ntile_band from marts.fct_zone_daypart_daily
              where n_valid_wait >= 30 and supply_ratio is not null) group by 1 order by 1""")
    r["flags"] = _q(con, """
        select count(*) as flagged_cells, count(distinct review_for_date) as days,
               count(*) / count(distinct review_for_date) as flags_per_day,
               avg(case when flagged_days_in_window >= 3 then 1 else 0 end) as share_recurring_3_of_7
        from reporting.rpt_daily_priorities""")
    r["flag_drivers"] = _q(con, """
        select primary_driver, count(*) as flags, avg(performance_effect_min) as mean_performance_effect_min
        from reporting.rpt_daily_priorities group by 1 order by 2 desc""")
    r["chronic_cells"] = _q(con, """
        select location_id, zone_name, borough, daypart, count(*) as days_flagged,
               avg(performance_effect_min) as mean_performance_effect_min, sum(excess_rider_minutes) as excess_rider_minutes
        from reporting.rpt_daily_priorities group by all order by days_flagged desc, excess_rider_minutes desc limit 15""")
    r["dq_by_company"] = _q(con, """
        select license_num, sum(n_rows) as rows, sum(n_duplicate) / sum(n_rows) as duplicate_share,
               sum(n_missing_on_scene) / sum(n_rows) as missing_on_scene_share,
               sum(n_negative_wait) / sum(n_rows) as negative_wait_share,
               sum(n_over_max_wait) / sum(n_rows) as over_max_wait_share,
               sum(n_wait_over_45m) / sum(n_rows) as over_45m_share,
               sum(n_wait_over_60m) / sum(n_rows) as over_60m_share,
               sum(n_unknown_zone) / sum(n_rows) as unknown_zone_share,
               sum(n_dst_corrected) as dst_corrected, sum(n_valid_wait) / sum(n_rows) as valid_share
        from intermediate.int_dq__monthly group by 1 order by 2 desc""")
    r["city_decomposition_monthly"] = city_decomposition(con, "month")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(r, indent=2, default=str))
    return r


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=cfg.REPO_ROOT / "reports" / "results" / "explore.json")
    run(ap.parse_args().out)


if __name__ == "__main__":
    main()

"""The Power BI export keeps the warehouse's numbers and its keys join to the dimensions."""
import duckdb

from dispatch_review import powerbi


def test_export_matches_warehouse(built_fixture, tmp_path):
    m = powerbi.export(tmp_path, built_fixture["warehouse"])
    assert set(m["tables"]) == set(powerbi.TABLES)
    con = duckdb.connect(str(built_fixture["warehouse"]), read_only=True)

    def pq(name):
        return f"read_parquet('{(tmp_path / (name + '.parquet')).as_posix()}')"

    # A DAX-style weighted mean (sum of seconds / count) reproduces the reporting table.
    n, max_diff, req_diff = con.execute(f"""
        with e as (select date_key, daypart_key, sum(sum_wait_s) / sum(n_valid_wait) / 60 as w,
                          sum(n_requests) as n
                   from {pq('FactZoneDaypartDaily')} group by all)
        select count(*), max(abs(e.w - c.wait_mean_min)), sum(abs(e.n - c.n_requests))
        from e join reporting.rpt_city_daily c on c.request_date = e.date_key and c.daypart = e.daypart_key
    """).fetchone()
    assert n > 0 and max_diff < 1e-9 and req_diff == 0

    # Hourly and daypart facts carry the same demand.
    a, b = con.execute(f"select (select sum(n_requests) from {pq('FactZoneHour')}),"
                       f" (select sum(n_requests) from {pq('FactZoneDaypartDaily')})").fetchone()
    assert a == b

    # Every fact key resolves to a dimension row (no orphan rows in Power BI relationships).
    checks = [("FactZoneDaypartDaily", "date_key", "DimDate"), ("FactZoneDaypartDaily", "zone_key", "DimZone"),
              ("FactZoneDaypartDaily", "daypart_key", "DimDaypart"), ("FactZoneHour", "hour_key", "DimHour"),
              ("FactZoneHour", "company_key", "DimCompany"), ("FactDailyPriorities", "zone_key", "DimZone"),
              ("FactDailyPriorities", "date_key", "DimDate")]
    for fact, key, dim in checks:
        orphans = con.execute(f"select count(*) from {pq(fact)} f anti join {pq(dim)} d using ({key})").fetchone()[0]
        assert orphans == 0, (fact, key, dim)
    # Dimension keys are unique.
    for dim, key in [("DimDate", "date_key"), ("DimZone", "zone_key"), ("DimDaypart", "daypart_key"),
                     ("DimHour", "hour_key"), ("DimCompany", "company_key")]:
        assert con.execute(f"select count(*) - count(distinct {key}) from {pq(dim)}").fetchone()[0] == 0
    con.close()


def test_expectation_measures_match_row_weighted_means(built_fixture, tmp_path):
    powerbi.export(tmp_path, built_fixture["warehouse"])
    f = f"read_parquet('{(tmp_path / 'FactZoneDaypartDaily.parquet').as_posix()}')"
    con = duckdb.connect()
    # Per borough-free grouping by date: the DAX-style measures equal the trip-weighted mean of
    # the row-level columns over rows that have them.
    diffs = con.execute(f"""
        select max(abs(dax_excess - row_excess)), max(abs(dax_mix + dax_perf - row_excess_mix)), count(*)
        from (
          select date_key,
            sum(sum_wait_s_with_baseline) / sum(n_valid_wait_with_baseline) / 60
              - sum(expected_wait_min_x_trips) / sum(n_valid_wait_with_baseline) as dax_excess,
            sum(excess_wait_min * n_valid_wait) filter (where base_wait_mean_min is not null)
              / sum(n_valid_wait) filter (where base_wait_mean_min is not null) as row_excess,
            sum(mix_effect_rider_min) / nullif(sum(n_valid_wait_with_mix), 0) as dax_mix,
            sum(performance_effect_rider_min) / nullif(sum(n_valid_wait_with_mix), 0) as dax_perf,
            sum(excess_wait_min * n_valid_wait) filter (where mix_effect_min is not null)
              / nullif(sum(n_valid_wait) filter (where mix_effect_min is not null), 0) as row_excess_mix
          from {f} group by date_key having sum(n_valid_wait_with_mix) > 0)
    """).fetchone()
    assert diffs[2] > 0
    assert diffs[0] < 1e-9 and diffs[1] < 1e-9

"""Histogram percentiles and the one-month rerun comparison, including empty inputs."""
from __future__ import annotations

import math

import duckdb
import numpy as np
import pytest

from dispatch_review.reliability import quantiles, rerun


def test_percentile_interpolates_inside_a_bin():
    counts = np.zeros(len(quantiles.EDGES_MIN))
    counts[3] = 100                                  # every ride waited 3 to 4 minutes
    assert quantiles.from_histogram(counts, 0.5) == pytest.approx(3.5)
    assert quantiles.from_histogram(counts, 0.9) == pytest.approx(3.9)


def test_percentile_in_open_bin_and_empty_histogram():
    counts = np.zeros(len(quantiles.EDGES_MIN))
    counts[-1] = 10                                  # everything at 120 minutes or more
    assert quantiles.from_histogram(counts, 0.5) == 120.0
    assert math.isnan(quantiles.from_histogram(np.zeros(5), 0.5))


def _table(con, name, rows):
    cols = ", ".join(f"{m} bigint" for m in rerun.MEASURES)
    con.execute(f"create table {name} (source_month varchar, pickup_hour timestamp, pu_location_id int, "
                f"license_num varchar, {cols})")
    for r in rows:
        con.execute(f"insert into {name} values (?, ?, ?, ?, {', '.join('?' * len(rerun.MEASURES))})", r)


def _row(n=10, late=2):
    vals = {m: 0 for m in rerun.MEASURES}
    vals.update(n_rows=n, n_included=n, n_late=late)
    return ["2026-03", "2026-03-02 08:00:00", 79, "HV0003", *vals.values()]


def test_identical_aggregates_compare_equal():
    con = duckdb.connect()
    _table(con, "a", [_row()])
    _table(con, "b", [_row()])
    out = rerun.compare("select * from a", "select * from b", con)
    assert out["identical"] and out["totals_fresh"] == out["totals_published"] == {"rows": 10, "included": 10, "late": 2}


def test_a_changed_count_and_an_empty_month_are_reported_not_raised():
    con = duckdb.connect()
    _table(con, "a", [_row(late=3)])
    _table(con, "b", [_row(late=2)])
    _table(con, "empty", [])
    diff = rerun.compare("select * from a", "select * from b", con)
    assert not diff["identical"] and diff["max_abs_diff_n_late"] == 1
    gone = rerun.compare("select * from empty", "select * from b", con)
    assert gone["totals_fresh"] == {"rows": 0, "included": 0, "late": 0}
    assert gone["only_published"] == 1 and not gone["identical"]

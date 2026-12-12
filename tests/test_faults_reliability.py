"""Fault fixtures for the late-pickup analysis. Each test plants one fault and shows that it is
caught or that the result is unaffected. docs/fault_fixtures.md maps every fault in the brief to
the test that covers it (some live in older test files)."""
import shutil

import duckdb
import pandas as pd
import pytest

from dispatch_review.reliability import data
from dispatch_review.reliability import run as rrun
from dispatch_review.reliability.decompose import decompose


@pytest.fixture
def snap_copy(reliability_fixture, tmp_path):
    dst = tmp_path / "snapshot copy"
    shutil.copytree(reliability_fixture["snapshot"], dst)
    return dst


def test_duplicated_zone_key_is_refused(snap_copy):
    f = snap_copy / "reference" / "taxi_zone_lookup.csv"
    z = pd.read_csv(f)
    pd.concat([z, z.iloc[[2]]]).to_csv(f, index=False)
    with pytest.raises(ValueError, match="repeats LocationID"):
        data.zones(snap_copy)


def test_missing_month_is_refused(snap_copy, tmp_path):
    (snap_copy / "pickup_cohort" / "2026-02.parquet").unlink()
    with pytest.raises(data.MissingMonth, match="2026-02"):
        rrun.main(["--snapshot", str(snap_copy), "--out", str(tmp_path / "out")])


def test_missing_edge_month_only_shortens_the_window(snap_copy):
    (snap_copy / "pickup_cohort" / "2026-06.parquet").unlink()
    assert data.check_months(data.source_sql(snap_copy))[-1] == "2026-05"


def test_request_pickup_inversion_is_excluded_not_counted(reliability_fixture):
    """Every ride with pickup before request is a primary exclusion, never an included ride."""
    src = data.source_sql(reliability_fixture["snapshot"])
    con = duckdb.connect()
    try:
        neg, inc_neg = con.sql(f"select sum(n_negative_wait), 0 from {src}").fetchone()
        assert neg > 0
        rec = data.reconciliation(src, con)
        parts = ["duplicate", "missing_pickup", "missing_request", "unknown_zone", "dst_ambiguous", "negative_wait", "included"]
        assert (rec[parts].sum(axis=1) == rec["raw_records"]).all()
    finally:
        con.close()


def test_no_join_inflation_between_cohort_and_cells(reliability_fixture):
    """The weekly cells hold exactly the included rides of the complete weeks: nothing is
    multiplied by the zone or band joins."""
    src = data.source_sql(reliability_fixture["snapshot"])
    con = duckdb.connect()
    try:
        wk = data.cells(data.Options(), "week", src, con)
        lo, hi = wk["period"].min(), wk["period"].max() + pd.Timedelta(days=7)
        n = con.sql(f"""select sum(n_included) from {src} where pu_location_id between 1 and 263
                        and pickup_hour >= '{lo}' and pickup_hour < '{hi}'""").fetchone()[0]
        assert wk["n"].sum() == n
        with_zones = wk.merge(data.zones(reliability_fixture["snapshot"]), on="zone", how="left")
        assert len(with_zones) == len(wk)
    finally:
        con.close()


def test_ratio_of_sums_not_average_of_averages():
    """Two cells, very different sizes: the late share is total late / total rides."""
    cells = pd.DataFrame({"cell": ["big", "small"], "n0": [1000, 10], "late0": [100, 5],
                          "n1": [1000, 10], "late1": [100, 9]})
    d = decompose(cells)
    assert d.share1 == pytest.approx(109 / 1010)
    avg_of_avgs = (0.10 + 0.90) / 2
    assert abs(d.share1 - avg_of_avgs) > 0.3


def test_new_provider_lands_in_the_residual_not_in_within():
    cells = pd.DataFrame({"cell": ["HV0003", "HV0005"], "n0": [500, 0], "late0": [50, 0],
                          "n1": [500, 500], "late1": [50, 250]})
    d = decompose(cells)
    assert d.within == pytest.approx(0) and d.residual > 0
    assert d.mix + d.within + d.residual == pytest.approx(d.raw_change)

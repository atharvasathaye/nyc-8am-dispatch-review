import pandas as pd

from dispatch_review.reliability import powerbi_kit


def test_kit_keys_resolve_and_sums_reconcile(reliability_fixture, tmp_path):
    out = tmp_path / "power bi kit"
    powerbi_kit.build(reliability_fixture["out"], out)
    t = {n: pd.read_csv(out / f"{n}.csv") for n in
         ["DimZone", "DimWeek", "FactZoneWeekCell", "FactZoneWeek", "FactReplayPick", "FactReplayWeek"]}
    assert t["DimZone"]["zone_key"].is_unique and t["DimWeek"]["week_key"].is_unique
    for f in ["FactZoneWeekCell", "FactZoneWeek", "FactReplayPick"]:
        assert set(t[f]["zone_key"]) <= set(t["DimZone"]["zone_key"])
        assert set(t[f]["week_key"]) <= set(t["DimWeek"]["week_key"])
    cells = pd.read_parquet(reliability_fixture["out"] / "weekly_cells.parquet")
    assert t["FactZoneWeekCell"]["rides"].sum() == cells["n"].sum()
    assert t["FactZoneWeekCell"]["late_rides"].sum() == cells["late"].sum()

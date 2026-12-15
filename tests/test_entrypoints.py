"""Command-line entry points of the experiments, Power BI export and reliability kit, plus
the bootstrap intervals that only run when --boot is above zero."""
import json
import sys

import numpy as np
import pandas as pd
import pytest

from dispatch_review import powerbi
from dispatch_review.analytics import experiments
from dispatch_review.reliability import contract as rcontract
from dispatch_review.reliability import powerbi_kit


def test_boot_ci_brackets_the_mean_and_is_seeded():
    rng = np.random.default_rng(1)
    df = pd.DataFrame({"request_date": np.repeat(pd.date_range("2025-01-01", periods=30), 5),
                       "v": rng.normal(10, 2, 150)})
    lo, hi = experiments._boot_ci(df, lambda x: x["v"].mean(), n_boot=200, seed=3)
    assert lo < df["v"].mean() < hi
    assert experiments._boot_ci(df, lambda x: x["v"].mean(), n_boot=200, seed=3) == [lo, hi]


def test_experiments_main_with_bootstrap(built_fixture, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DR_WAREHOUSE", str(built_fixture["warehouse"]))
    monkeypatch.setattr(sys, "argv", ["experiments", "--out", str(tmp_path), "--seeds", "1", "--boot", "20",
                                      "--warmup-weeks", "2", "--val-weeks", "2", "--test-weeks", "2", "--synthetic"])
    experiments.main()
    printed = json.loads(capsys.readouterr().out)
    assert "runtime_s" in printed and "split" in printed
    saved = json.loads((tmp_path / "experiments.json").read_text())
    assert saved["synthetic"] is True
    cis = [v for row in saved["injection"]["test"] for k, v in row.items() if k.endswith("_ci95")]
    assert cis and all(lo <= hi for lo, hi in cis)


def test_powerbi_main_prints_row_counts(built_fixture, tmp_path, capsys):
    powerbi.main(["--out", str(tmp_path), "--warehouse", str(built_fixture["warehouse"])])
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    out = capsys.readouterr().out
    for name, t in manifest["tables"].items():
        assert name in out and f"{t['rows']:,}" in out


def test_powerbi_kit_main(reliability_fixture, tmp_path, capsys):
    powerbi_kit.main(["--results", str(reliability_fixture["out"]), "--out", str(tmp_path)])
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    out = capsys.readouterr().out
    assert set(manifest) == {"DimZone", "DimWeek", "FactZoneWeekCell", "FactZoneWeek",
                             "FactReplayPick", "FactReplayWeek"}
    assert all(f"{k}: {v['rows']:,} rows" in out for k, v in manifest.items())


@pytest.mark.parametrize("hour,weekday,band", [(0, 0, "weekday_overnight"), (8, 2, "weekday_am_peak"),
                                               (12, 5, "weekend_midday"), (17, 6, "weekend_pm_peak"),
                                               (22, 4, "weekday_evening")])
def test_time_band(hour, weekday, band):
    assert rcontract.time_band(hour, weekday) == band


def test_daypart_rejects_an_hour_out_of_range():
    with pytest.raises(ValueError):
        rcontract.daypart(24)

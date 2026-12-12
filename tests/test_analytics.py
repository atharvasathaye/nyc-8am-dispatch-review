"""The pandas detector must reproduce the dbt reporting models exactly, and the experiment
runner must complete end to end (on the SYNTHETIC fixture; nothing here is a result)."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from dispatch_review.analytics import detector as d
from dispatch_review.analytics import experiments, inject, panel

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def con(built_fixture):
    c = panel.connect(built_fixture["warehouse"])
    yield c
    c.close()


def test_detector_matches_dbt(con):
    cells = d.detect(panel.components(con))
    sql = con.sql("select * from reporting.rpt_zone_daypart_problems").df()
    sql["request_date"] = pd.to_datetime(sql["request_date"])
    m = sql.merge(cells, on=d.CELL, suffixes=("_sql", "_py"), how="outer", indicator=True)
    assert (m["_merge"] == "both").all()
    for c in ["wait_mean_min", "base_wait_mean_min", "expected_mix_wait_min", "performance_effect_min",
              "effect_se_min", "performance_z"]:
        a, b = m[f"{c}_sql"].to_numpy(float), m[f"{c}_py"].to_numpy(float)
        assert np.array_equal(np.isnan(a), np.isnan(b)), c
        assert np.nanmax(np.abs(a - b)) < 1e-9, c
    assert (m["is_flagged_sql"] == m["is_flagged_py"]).all()


def test_priority_ranks_match_dbt(con):
    sc = d.score(d.detect(panel.components(con)))
    pr = con.sql("select review_for_date as request_date, location_id, daypart, priority_rank, priority_score "
                 "from reporting.rpt_daily_priorities").df()
    pr["request_date"] = pd.to_datetime(pr["request_date"])
    m = pr.merge(sc, on=d.CELL, how="outer", indicator=True)
    assert (m["_merge"] == "both").all()
    assert (m["priority_rank_x"] == m["priority_rank_y"]).all()
    assert (m["priority_score_x"] - m["priority_score_y"]).abs().max() < 1e-4  # dbt rounds to 4 dp


def test_injected_shift_is_exact(con):
    """A +2 minute shift on every trip must move the cell mean by exactly 2 and leave the sd alone."""
    k = panel.components(con)
    clean = d.detect(k)
    target = clean[clean["eligible"]].iloc[[-1]][d.CELL].assign(delta_min=2.0)
    plan = inject.Plan(target, target.iloc[0:0][d.CELL].assign(factor=3.0))
    after = d.detect(inject.apply(k, plan, inject.component_baselines(k, d.DetectorParams())))
    a = clean.merge(target, on=d.CELL).iloc[0]
    b = after.merge(target, on=d.CELL).iloc[0]
    assert b["wait_mean_min"] - a["wait_mean_min"] == pytest.approx(2.0, abs=1e-9)
    assert b["wait_sd_min"] == pytest.approx(a["wait_sd_min"], abs=1e-6)


def test_decoy_does_not_change_component_means(con):
    k = panel.components(con)
    clean = d.detect(k)
    target = clean[clean["eligible"]].iloc[[-1]][d.CELL].assign(factor=3.0)
    plan = inject.Plan(target.iloc[0:0][d.CELL].assign(delta_min=1.0), target)
    k2 = inject.apply(k, plan, inject.component_baselines(k, d.DetectorParams()))
    sel = k.merge(target[d.CELL], on=d.CELL)
    sel2 = k2.merge(target[d.CELL], on=d.CELL)
    mean1 = sel["sum_wait_s"] / sel["n_valid_wait"].where(sel["n_valid_wait"] > 0)
    mean2 = sel2["sum_wait_s"] / sel2["n_valid_wait"].where(sel2["n_valid_wait"] > 0)
    assert np.allclose(mean1.dropna(), mean2.dropna())
    assert sel2["n_valid_wait"].sum() > sel["n_valid_wait"].sum()


def test_experiments_run_end_to_end(built_fixture, tmp_path, monkeypatch):
    monkeypatch.setenv("DR_WAREHOUSE", str(built_fixture["warehouse"]))
    r = experiments.run(tmp_path, warmup_weeks=2, val_weeks=2, test_weeks=2, seeds=1, n_boot=0, synthetic=True)
    saved = json.loads((tmp_path / "experiments.json").read_text())
    assert saved["synthetic"] is True
    names = {m["method"] for m in r["injection"]["test"]}
    assert "priority_score (production)" in names and "highest_wait" in names
    for m in r["injection"]["test"]:
        assert 0 <= m["problem_recall_at_5"] <= 1
    assert r["expected_wait_models"]["windows"]["test"]["noise_floor_wmae_min"] > 0

    # The results report renders from these files and carries the synthetic-data banner.
    from dispatch_review import report
    md = report.build(tmp_path)
    assert report.BANNER in md
    assert "## Detection on planted problems" in md and "## Expected-wait models" in md
    assert "agent_eval.json not found" in md

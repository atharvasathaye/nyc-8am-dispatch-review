"""Second-round forecasting rankings: no future data reaches a decision, the simple baselines
match round one exactly, and the method carried forward is chosen on development weeks only."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from test_replay import panel

from dispatch_review.reliability import forecast as F
from dispatch_review.reliability import replay
from dispatch_review.reliability.weekly import all_candidates


@pytest.fixture(scope="module")
def cells():
    return panel()


@pytest.fixture(scope="module")
def zone_info():
    return pd.DataFrame({"zone": range(1, 26), "borough": ["Manhattan"] * 12 + ["Queens"] * 13,
                         "zone_name": [f"Z{i}" for i in range(1, 26)]})


def _cand(cells, zone_info):
    return all_candidates(cells).merge(zone_info, on="zone", how="left")


@pytest.fixture(scope="module")
def scored(cells, zone_info):
    p = F.panel(cells, _cand(cells, zone_info))
    return p, F.score_table(p)


def test_scores_at_a_week_ignore_everything_after_it(cells, zone_info, scored):
    p, s = scored
    w = sorted(cells["period"].unique())[18]
    bad = cells.copy()
    later = bad["period"] > w
    bad.loc[later, "late"] = bad.loc[later, "n"]          # every future ride late
    pb = F.panel(bad, _cand(bad, zone_info))
    sb = F.score_table(pb)
    a = s[p["week"] == w].assign(zone=p["zone"]).sort_values("zone").reset_index(drop=True)
    b = sb[pb["week"] == w].assign(zone=pb["zone"]).sort_values("zone").reset_index(drop=True)
    pd.testing.assert_frame_equal(a, b)


def test_baselines_match_round_one(cells, zone_info, scored):
    p, s = scored
    m, _ = F.replay(p, s)
    r1, _ = replay.run(cells, zone_info, ["highest_volume", "last_week_excess"])
    keys = ["week", "k", "method"]
    a = m[m["method"].isin(F.BASELINES + ["oracle"])].sort_values(keys).reset_index(drop=True)
    b = r1.sort_values(keys).reset_index(drop=True)
    pd.testing.assert_series_equal(a["captured"], b["captured"], check_names=False)


def test_choice_uses_development_weeks_only(scored):
    p, s = scored
    m, _ = F.replay(p, s)
    dev, hold = replay.split(m, holdout_weeks=6)
    chosen = F.choose(m, dev)
    bad = m.copy()
    others = bad["week"].isin(hold) & (bad["method"] != chosen)
    bad.loc[others, "captured"] *= 100                     # any holdout result, however lopsided
    assert F.choose(bad, dev) == chosen
    assert chosen in F.METHODS


def test_planted_deterioration_is_found_by_the_models(scored):
    p, s = scored
    m, picks = F.replay(p, s)
    late = picks[(picks["week"] >= p["week"].sort_values().unique()[14]) & (picks["method"] == "lgbm")]
    assert {7, 11} <= set(late["zone"])
    assert np.all(m["captured"] <= m["oracle"] + 1e-9)

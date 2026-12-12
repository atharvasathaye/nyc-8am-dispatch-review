"""Replay mechanics on a synthetic weekly panel: no future data reaches a decision, the oracle
bounds every method, and a planted persistent deterioration is found."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from dispatch_review.reliability import contract as C
from dispatch_review.reliability import replay
from dispatch_review.reliability.weekly import all_candidates, outcomes

BANDS = ["weekday_am_peak", "weekday_pm_peak", "weekend_midday"]
PLANTED = {7: 14, 11: 20}          # zone -> first week index of a lasting +12 point deterioration


def panel(n_weeks=30, n_zones=25, seed=3) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    start = pd.Timestamp("2026-01-05")
    rows = []
    for w in range(n_weeks):
        for z in range(1, n_zones + 1):
            base = 0.05 + 0.01 * (z % 7)
            for b in BANDS:
                for p in ("HV0003", "HV0005"):
                    n = int(rng.integers(150, 260))
                    r = base + (0.12 if z in PLANTED and w >= PLANTED[z] else 0.0)
                    rows.append((start + pd.Timedelta(weeks=w), z, b, p, n, int(rng.binomial(n, r))))
    return pd.DataFrame(rows, columns=["period", "zone", "band", "provider", "n", "late"])


@pytest.fixture(scope="module")
def cells():
    return panel()


@pytest.fixture(scope="module")
def zone_info():
    return pd.DataFrame({"zone": range(1, 26), "borough": ["Manhattan"] * 12 + ["Queens"] * 13,
                         "zone_name": [f"Z{i}" for i in range(1, 26)]})


def test_decision_ignores_future_weeks(cells):
    """Corrupting every week after t must not change anything computed for decision week t."""
    w = sorted(cells["period"].unique())[12]
    bad = cells.copy()
    later = bad["period"] > w
    bad.loc[later, "late"] = bad.loc[later, "n"]          # every future ride late
    a = all_candidates(cells).query("week == @w").reset_index(drop=True)
    b = all_candidates(bad).query("week == @w").reset_index(drop=True)
    pd.testing.assert_frame_equal(a, b)
    rng = np.random.default_rng(0)
    for m in [*replay.BASELINES[:-1], *replay.GRID]:
        assert replay.pick(a, m, 5, rng) == replay.pick(b, m, 5, rng)


def test_outcome_uses_reference_frozen_at_decision(cells):
    w = sorted(cells["period"].unique())[12]
    bad = cells.copy()
    nxt = w + pd.Timedelta(days=7)
    o1 = outcomes(cells, w).set_index("zone")
    bad.loc[bad["period"] > nxt, "late"] = 0                  # weeks after t+1 must not matter
    o2 = outcomes(bad, w).set_index("zone")
    pd.testing.assert_series_equal(o1["next_excess"], o2["next_excess"])


def test_oracle_bounds_every_method_and_planted_zone_is_found(cells, zone_info):
    metrics, picks = replay.run(cells, zone_info, [*replay.BASELINES, replay.Challenger()], capacities=(5,))
    by = metrics.groupby(["week", "k"])
    for _, g in by:
        orc = g.loc[g["method"] == "oracle", "captured"].iloc[0]
        assert (g["captured"] <= orc + 1e-9).all()
    # each planted deterioration is picked in the three weeks after it starts (later on, it is
    # inside the 8-week baseline and is no longer a change, which is the intended behaviour)
    ch = picks[picks["method"] == replay.Challenger().name]
    t0 = pd.Timestamp("2026-01-05")
    for zone, onset in PLANTED.items():
        for i in range(3):
            wk = t0 + pd.Timedelta(weeks=onset + i)
            assert zone in set(ch.loc[ch["week"] == wk, "zone"]), (zone, wk)


def test_capacity_rows_and_random_is_seeded(cells, zone_info):
    m1, _ = replay.run(cells, zone_info, ["random"], capacities=C.CAPACITIES)
    m2, _ = replay.run(cells, zone_info, ["random"], capacities=C.CAPACITIES)
    pd.testing.assert_frame_equal(m1, m2)
    assert set(m1["k"]) == set(C.CAPACITIES)

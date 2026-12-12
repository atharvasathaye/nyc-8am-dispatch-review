"""The prose metric contract and the code constants must agree."""
from __future__ import annotations

from pathlib import Path

from dispatch_review.reliability import contract as C

DOC = (Path(__file__).resolve().parents[1] / "docs" / "metric_contract.md").read_text()


def test_threshold_and_capacity():
    assert C.LATE_THRESHOLD_S == 600 and "wait **> 600 s**" in DOC
    assert C.REVIEWS_PER_WEEK == 5


def test_baselines_support_and_suppression():
    assert C.DAILY_BASELINE_DAYS == 8 and "**8 preceding same weekdays**" in DOC
    assert C.WEEKLY_BASELINE_WEEKS == 8 and "**8 weeks before it**" in DOC
    assert C.SUPPORT == (200, 800) and "200 rides in the week and 800" in DOC
    assert C.SUPPORT_ALTERNATIVES == ((100, 400), (500, 2000)) and "100/400 and 500/2000" in DOC
    assert C.SUPPRESS_BELOW == 30 and "fewer than 30 rides" in DOC


def test_replay_rules():
    assert C.HOLDOUT_WEEKS == 12 and "final 12 evaluable weeks" in DOC
    assert C.MATERIAL_EXCESS_RIDES == 25 and C.MATERIAL_EFFECT_PP == 1.0
    assert "at least 25 late rides and at least 1 point" in DOC
    assert str(C.RANDOM_SEED) in DOC


def test_dst_dates():
    for d in C.DST_DATES:
        assert str(d) in DOC

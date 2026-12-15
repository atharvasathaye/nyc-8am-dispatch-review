"""The descriptive tables and the snapshot profile, run on the synthetic warehouse. Checks that
each table is filled and that the shift-share pieces add up to the change they split."""
from __future__ import annotations

import json
import sys

import pytest

from dispatch_review import profile_snapshot
from dispatch_review.analytics import explore


def test_explore_run(built_fixture, tmp_path, monkeypatch):
    monkeypatch.setenv("DR_WAREHOUSE", str(built_fixture["warehouse"]))
    out = tmp_path / "x" / "explore.json"
    monkeypatch.setattr(sys, "argv", ["explore", "--out", str(out)])
    explore.main()
    r = json.loads(out.read_text())
    for key in ("monthly", "daypart", "borough", "company", "wav", "airport", "holiday",
                "supply_vs_wait", "flags", "dq_by_company", "city_decomposition_monthly"):
        assert r[key], key
    assert sum(m["requests"] for m in r["monthly"]) > 0
    first, *rest = r["city_decomposition_monthly"]
    assert first["change_vs_first_min"] == pytest.approx(0, abs=1e-9)
    for p in rest:
        # mix + performance is the whole change by construction
        assert p["mix_effect_min"] + p["performance_effect_min"] == pytest.approx(p["change_vs_first_min"], abs=1e-6)


def test_weekly_decomposition(con):
    weeks = explore.city_decomposition(con, "week")
    assert len(weeks) > 4 and weeks[0]["valid_waits"] > 0


def test_profile_snapshot(built_fixture, tmp_path, monkeypatch):
    snap = built_fixture["data_dir"] / "snapshot"
    out = tmp_path / "profile.json"
    monkeypatch.setattr(sys, "argv", ["profile", "--snapshot", str(snap), "--out", str(out)])
    profile_snapshot.main()
    p = json.loads(out.read_text())
    assert p["totals"]["trips"] > 0 and p["totals"]["pickup_zones"] > 0
    assert sum(c["n_rows"] for c in p["by_company"]) >= p["totals"]["trips"]
    assert p["by_month_company"] and isinstance(p["raw_files"], dict)

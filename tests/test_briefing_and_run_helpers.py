"""The daily briefing's other shapes (no flags, repeat problems, the command line) and the
reliability run's small helpers (JSON conversion, histogram quantile error on trip samples)."""
from __future__ import annotations

import json

import duckdb
import numpy as np
import pandas as pd
import pytest

from dispatch_review import briefing
from dispatch_review.agent import sqlguard
from dispatch_review.reliability import run as rrun


def _dates(built_fixture):
    con = sqlguard.agent_connection(str(built_fixture["warehouse"]))
    try:
        unflagged = con.execute("""select request_date from reporting.rpt_city_daily
                                   where request_date not in (select review_for_date from reporting.rpt_daily_priorities)
                                   order by 1 desc limit 1""").fetchone()
        busiest = con.execute("""select review_for_date from reporting.rpt_daily_priorities
                                 group by 1 order by count(*) desc, 1 limit 1""").fetchone()
    finally:
        con.close()
    return unflagged and unflagged[0], busiest[0]


def test_briefing_for_a_quiet_day(built_fixture):
    quiet, _ = _dates(built_fixture)
    if quiet is None:
        pytest.skip("every fixture day has a flag")
    b = briefing.build(str(quiet), built_fixture["warehouse"])
    assert b["verified"], b["problems"]
    assert "Nothing passed the flag thresholds for this date." in b["markdown"] and b["recommendations"] == []


def test_briefing_lists_repeat_problems(built_fixture, monkeypatch):
    _, busy = _dates(built_fixture)
    monkeypatch.setattr(briefing, "REPEAT_MIN", 1)
    b = briefing.build(str(busy), built_fixture["warehouse"])
    assert b["verified"], b["problems"]
    assert "## Repeat problems (flagged on 1 or more of the last 7 days)" in b["markdown"]


def test_briefing_command_line(built_fixture, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("DR_WAREHOUSE", str(built_fixture["warehouse"]))
    briefing.main([])
    assert capsys.readouterr().out.startswith("# 8 AM Dispatch Review")
    briefing.main(["--out", str(tmp_path / "out")])
    md = list((tmp_path / "out").glob("briefing_*.md"))
    js = json.loads(next((tmp_path / "out").glob("briefing_*.json")).read_text())
    assert len(md) == 1 and js["verified"]
    monkeypatch.setattr(briefing, "build", lambda d: {"verified": False, "problems": ["9.9 not in evidence"]})
    with pytest.raises(SystemExit) as e:
        briefing.main([])
    assert e.value.code == 2 and "9.9 not in evidence" in capsys.readouterr().err


def test_jsonable():
    j = rrun._jsonable
    assert j(pd.Timestamp("2026-03-02 08:00")) == "2026-03-02"
    assert j(np.int64(3)) == 3 and isinstance(j(np.int64(3)), int)
    assert j(np.float32(1.5)) == 1.5 and j(np.float64("nan")) is None
    assert j(float("nan")) is None and j({1}) == "{1}"


def test_histogram_error_on_trip_samples(tmp_path):
    rng = np.random.default_rng(0)
    req = pd.Timestamp("2026-03-02 08:00") + pd.to_timedelta(rng.integers(0, 3600, 2000), unit="s")
    wait = pd.to_timedelta(rng.gamma(2.0, 150.0, 2000).round(), unit="s")
    df = pd.DataFrame({"request_datetime": req, "pickup_datetime": req + wait})
    df.loc[0, "pickup_datetime"] = df.loc[0, "request_datetime"] - pd.Timedelta(minutes=1)   # dropped: negative
    (tmp_path / "trip_samples").mkdir()
    df.to_parquet(tmp_path / "trip_samples" / "random_2026-03.parquet")
    out = rrun.histogram_error(tmp_path, duckdb.connect())
    m = out["2026-03"]
    assert m["rides"] == 1999
    assert m["abs_error_p50_min"] == pytest.approx(abs(m["p50_exact_min"] - m["p50_histogram_min"]))
    assert m["abs_error_p50_min"] < 1.0 and m["abs_error_p90_min"] < 1.5

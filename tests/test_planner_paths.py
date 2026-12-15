"""The offline planner's less common paths: aliases, unknown or empty zones, SQL edge cases, a rank
past the end of the list, missing baselines, rain, and ranges with no trips."""
from __future__ import annotations

import pytest

from dispatch_review.agent import planner, sqlguard
from dispatch_review.agent.tools import Toolbox


@pytest.fixture
def tb(built_fixture):
    con = sqlguard.agent_connection(str(built_fixture["warehouse"]))
    yield Toolbox(con)
    con.close()   # an open agent connection blocks other configurations on the same file


def _one(tb, sql):
    return tb._q(sql)[0]


def test_alias_and_daypart_inference(tb):
    jfk = next(z for z in tb.zones() if z["zone_name"] == "JFK Airport")
    plan = planner.parse("Why were waits long at JFK yesterday?", tb)
    assert plan.location_id == jfk["location_id"] and plan.intent == "explain" and plan.daypart is None
    d = planner.answer("Why were waits long at JFK yesterday?", tb)
    assert "JFK Airport" in d.text
    assert any(c.tool == "run_sql" for c in tb.calls)   # the daypart was looked up


def test_named_zone_and_unknown_zone(tb):
    z = _one(tb, """select zone_name from reporting.rpt_zone_daypart_problems
                    where zone_name not like '%/%' and zone_name not like '% %' group by 1
                    order by sum(n_requests) desc limit 1""")["zone_name"]
    plan = planner.parse(f"How were waits in {z}?", tb)
    assert plan.zone_name == z and plan.intent == "trend"
    plan = planner.parse(f"How were waits in {z} during the am peak?", tb)
    assert plan.intent == "explain"
    d = planner.answer("How were waits in Atlantis Heights?", tb)
    assert d.refused and d.refusal_reason == "unknown zone" and "Atlantis Heights" in d.text


def test_sql_edge_cases(tb):
    d = planner.answer("sql:", tb)
    assert d.refused and "no SQL to run" in d.text
    assert planner.answer("select * from marts.dim_zone where location_id = -5", tb).text == \
        "The query ran and returned no rows."
    d = planner.answer("select request_date, wait_mean_min from reporting.rpt_city_daily order by 1 limit 1", tb)
    line = d.text.splitlines()[-1]
    assert line.count("-") == 2 and "." in line.split("|")[1]


def test_rank_past_the_end(tb):
    d, n = _one(tb, """select review_for_date as d, count(*) as n from reporting.rpt_daily_priorities
                       group by 1 order by 2 limit 1""").values()
    rank = n + 1
    out = planner.answer(f"Why is number {rank} on the list on {d}?", tb)
    assert out.refused and out.refusal_reason == "rank out of range"


def test_explain_without_trips_or_baseline(tb):
    first = tb.coverage()["first_date"]
    z = tb.zones()[0]
    has_rows = tb._q("select count(*) as n from reporting.rpt_zone_daypart_problems where request_date = ?", [first])[0]["n"]
    if has_rows:
        # the first day has trips but no baseline weeks behind it
        r = _one(tb, f"select location_id, daypart from reporting.rpt_zone_daypart_problems where request_date = date '{first}' limit 1")
        out = planner._explain(planner.Plan("explain", location_id=r["location_id"], date=first, daypart=r["daypart"]), tb)
        assert "isn't enough baseline history" in out.text
    else:
        plan = planner.Plan("explain", location_id=z["location_id"], zone_name=z["zone_name"], date=first)
        assert planner._explain(plan, tb).text == f"{z['zone_name']} had no trips on {first}."
        plan.daypart = "am_peak"
        assert "had no trips in the am_peak daypart" in planner._explain(plan, tb).text
        trend = planner.Plan("trend", location_id=z["location_id"], zone_name=z["zone_name"], start=first, end=first)
        assert "had no trips between" in planner._trend(trend, tb).text


def test_rain_is_cited(tb):
    wet = tb._q("""select request_date, location_id, daypart from reporting.rpt_zone_daypart_problems
                   where precip_mm > 0 order by precip_mm desc limit 1""")
    if not wet:
        pytest.skip("fixture has no rain")
    w = wet[0]
    out = planner._explain(planner.Plan("explain", location_id=w["location_id"], date=w["request_date"],
                                        daypart=w["daypart"]), tb)
    assert "mm of rain fell" in out.text


def test_trend_and_city_without_data(tb):
    assert planner._trend(planner.Plan("trend"), tb).refusal_reason == "no zone given"
    import datetime as dt
    out = planner._city(planner.Plan("city", date=dt.date(2001, 1, 1)), tb)
    assert out.text == "There are no trips between 2001-01-01 and 2001-01-01 in the data."


def test_formatting_helpers():
    assert planner._fmt(None) == "n/a" and planner._fmt(-0.01) == "0.0"
    assert planner._pct(None) == "n/a" and planner._dp("odd") == "odd"


def test_empty_results_are_said_plainly(tb, monkeypatch):
    from dispatch_review.agent.tools import ToolResult

    def empty(note=""):
        return lambda *a, **k: ToolResult("E0", "x", {}, [], note, {})
    monkeypatch.setattr(tb, "run_sql", empty())
    monkeypatch.setattr(tb, "explain_problem", empty("Midtown had no trips in the am_peak daypart on 2026-01-05"))
    monkeypatch.setattr(tb, "zone_trend", empty())
    import datetime as dt
    d = dt.date(2026, 1, 5)
    plan = planner.Plan("explain", location_id=1, zone_name="Midtown", date=d)
    assert planner._explain(plan, tb).text == "Midtown had no trips on 2026-01-05."
    plan.daypart = "am_peak"
    assert planner._explain(plan, tb).text == "Midtown had no trips in the am_peak daypart on 2026-01-05."
    trend = planner.Plan("trend", location_id=1, zone_name="Midtown", start=d, end=d)
    assert planner._trend(trend, tb).text == "Midtown had no trips between 2026-01-05 and 2026-01-05."

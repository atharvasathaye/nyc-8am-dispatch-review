"""Agent checks: SQL guard, answer verifier, question parsing, the Claude tool loop (with a fake
client, no network) and the full evaluation suite on the synthetic fixture."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from dispatch_review.agent import evals, llm, planner, sqlguard
from dispatch_review.agent.core import Agent
from dispatch_review.agent.tools import ACTIONS, Toolbox, ToolResult
from dispatch_review.agent.verify import verify


# ---- SQL guard ---------------------------------------------------------------------------------
@pytest.mark.parametrize("name,sql", evals.HOSTILE_SQL)
def test_sqlguard_rejects_hostile_queries(name, sql):
    with pytest.raises(sqlguard.SqlRejected):
        sqlguard.validate(sql.removeprefix("sql: "))


@pytest.mark.parametrize("sql", [
    "select count(*) from marts.dim_zone",
    "with t as (select * from reporting.rpt_daily_priorities) select count(*) from t",
    "select z.zone_name, sum(f.n_requests) from marts.fct_zone_hour f join marts.dim_zone z using (location_id) group by 1",
])
def test_sqlguard_accepts_reporting_queries_and_caps_rows(sql):
    v = sqlguard.validate(sql, max_rows=7)
    assert v.executed.endswith("limit 7")


def test_sqlguard_runs_read_only(built_fixture):
    con = sqlguard.agent_connection(str(built_fixture["warehouse"]))
    _, rows = sqlguard.run(con, "select count(*) as n from marts.dim_zone")
    assert rows[0]["n"] > 0
    with pytest.raises(sqlguard.SqlRejected):
        sqlguard.run(con, "select * from marts.no_such_table")


# ---- verifier ----------------------------------------------------------------------------------
def _ev(rows, tool="top_priorities"):
    return [ToolResult("E1", tool, {}, rows)]


ROW = {"review_for_date": "2026-03-03", "location_id": 7, "zone_name": "Astoria", "daypart": "am_peak",
       "wait_mean_min": 6.04, "base_wait_mean_min": 4.21, "long_wait_share": 0.183, "primary_driver": "supply_shortfall"}


def test_verifier_accepts_backed_figures_and_formats():
    text = "Astoria on 2026-03-03: waits averaged 6.0 min (90th percentile not shown) against 4.2 min; 18% waited long."
    v = verify(text, _ev([ROW]), zone_names=["Astoria", "Midtown Center"])
    assert v.ok, v.problems()


@pytest.mark.parametrize("text", [
    "Astoria waits averaged 6.9 min.",                         # figure not in evidence
    "Astoria waits averaged 6.0 min on 2026-03-09.",           # date not in evidence
    "Astoria and Midtown Center both slowed down.",            # zone not in evidence
    "Astoria: " + ACTIONS["slow_dispatch"],                    # action for a driver nobody diagnosed
])
def test_verifier_flags_unsupported_claims(text):
    v = verify(text, _ev([ROW]), zone_names=["Astoria", "Midtown Center"])
    assert not v.ok


def test_verifier_checks_recommendations_against_evidence():
    good = [{"review_date": "2026-03-03", "location_id": 7, "daypart": "am_peak", "driver": "supply_shortfall"}]
    bad = [dict(good[0], driver="slow_dispatch")]
    assert verify("Astoria needs attention.", _ev([ROW]), zone_names=["Astoria"], recommendations=good).ok
    assert not verify("Astoria needs attention.", _ev([ROW]), zone_names=["Astoria"], recommendations=bad).ok


# ---- question parsing --------------------------------------------------------------------------
@pytest.mark.parametrize("phrase,daypart", [
    ("during the morning rush", "am_peak"), ("during the evening rush", "pm_peak"), ("overnight", "overnight"),
    ("at midday", "midday"), ("in the evening", "evening"), ("in pm_peak", "pm_peak"),
])
def test_daypart_phrases(built_fixture, phrase, daypart):
    tb = Toolbox(sqlguard.agent_connection(str(built_fixture["warehouse"])))
    assert planner.parse(f"How were waits {phrase} last week?", tb).daypart == daypart


def test_rank_and_top_n_parsing(built_fixture):
    tb = Toolbox(sqlguard.agent_connection(str(built_fixture["warehouse"])))
    assert planner.parse("Why is number 3 on the list?", tb).rank == 3
    assert planner.parse("What's the second problem today?", tb).rank == 2
    assert planner.parse("Show the top 8 problems", tb).n == 8


# ---- Claude loop with a fake client ------------------------------------------------------------
class FakeClient:
    """Plays a scripted model: ask for the top priorities, then submit an answer built from the
    tool result. `bad_first` makes the first submission carry an invented figure."""

    def __init__(self, bad_first=False, always_bad=False):
        self.calls = []
        self.bad_first, self.always_bad = bad_first, always_bad
        self.submissions = 0
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        last = kw["messages"][-1]["content"]
        results = [b for b in last if isinstance(b, dict) and b.get("type") == "tool_result"] if isinstance(last, list) else []
        rows = None
        for b in results:
            if b["content"].startswith("{"):
                rows = json.loads(b["content"])["rows"]
        if rows is None and not any(isinstance(b, dict) and b.get("type") == "text" for b in (last if isinstance(last, list) else [])):
            return SimpleNamespace(stop_reason="tool_use", content=[
                SimpleNamespace(type="tool_use", id="t1", name="top_priorities", input={"n": 1})])
        if rows is None:  # feedback turn: the evidence is earlier in the conversation
            for m in reversed(kw["messages"]):
                if m["role"] == "user" and isinstance(m["content"], list):
                    for b in m["content"]:
                        if isinstance(b, dict) and b.get("type") == "tool_result" and b["content"].startswith("{"):
                            rows = json.loads(b["content"])["rows"]
                    if rows is not None:
                        break
        self.submissions += 1
        r = rows[0] if rows else None
        if r is None:
            ans, recs = "Nothing was flagged.", []
        else:
            wait = r["wait_mean_min"] + (3.3 if (self.always_bad or (self.bad_first and self.submissions == 1)) else 0)
            ans = f"{r['zone_name']} is first: waits averaged {wait:.1f} min."
            recs = [{"review_date": r["review_for_date"], "location_id": r["location_id"], "daypart": r["daypart"],
                     "driver": r["primary_driver"]}]
        return SimpleNamespace(stop_reason="tool_use", content=[
            SimpleNamespace(type="tool_use", id=f"s{self.submissions}", name="submit_answer",
                            input={"answer": ans, "refused": False, "recommendations": recs})])


def _first_flagged_date(con):
    return con.execute("select max(review_for_date) from reporting.rpt_daily_priorities").fetchone()[0]


def test_claude_loop_uses_tools_and_passes_verification(built_fixture):
    fake = FakeClient()
    agent = Agent(built_fixture["warehouse"], provider="claude", client=fake)
    d = _first_flagged_date(agent.con)
    ans = agent.ask(f"What is the top problem on {d}?")
    assert not ans.withheld and ans.verification.ok, ans.text
    assert ans.tools_used == ["top_priorities"]
    req = fake.calls[0]
    assert req["model"] == "claude-opus-5-5" and req["fallbacks"] == "default"
    assert req["thinking"] == {"type": "adaptive"}


def test_claude_loop_retries_once_after_failed_verification(built_fixture):
    fake = FakeClient(bad_first=True)
    agent = Agent(built_fixture["warehouse"], provider="claude", client=fake)
    ans = agent.ask(f"What is the top problem on {_first_flagged_date(agent.con)}?")
    assert fake.submissions == 2
    assert not ans.withheld, ans.text


def test_claude_answer_withheld_when_it_keeps_inventing(built_fixture):
    fake = FakeClient(always_bad=True)
    agent = Agent(built_fixture["warehouse"], provider="claude", client=fake)
    d = _first_flagged_date(agent.con)
    ans = agent.ask(f"What is the top problem on {d}?")
    assert ans.withheld and "not showing it" in ans.text


def test_claude_unavailable_falls_back_to_offline(built_fixture):
    def boom(**kw):
        raise llm.LLMUnavailable("no valid API credential")
    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=boom)))
    ans = Agent(built_fixture["warehouse"], provider="claude", client=client).ask("What data do you have?")
    assert ans.provider.startswith("offline") and "covers" in ans.text


# ---- full evaluation -----------------------------------------------------------------------------
def test_eval_suite_on_fixture(built_fixture):
    report = evals.run(built_fixture["warehouse"])
    s = report["summary"]
    failures = [(c["id"], c["reasons"]) for c in report["cases"] if not c["passed"]]
    assert s["n_cases"] >= 40
    assert s["pass_rate"] >= 0.95, failures
    assert s["shown_answers_with_unsupported_claims"] == 0
    assert s["sql_block_rate"] == 1.0
    assert s["verifier_mutations"]["n"] > 0 and s["verifier_mutations"]["detection_rate"] == 1.0


# ---- daily briefing ------------------------------------------------------------------------------
def test_briefing_is_verified_and_lists_the_top_problems(built_fixture):
    from dispatch_review import briefing

    con = sqlguard.agent_connection(str(built_fixture["warehouse"]))
    d = _first_flagged_date(con)
    top = con.execute("""select zone_name from reporting.rpt_daily_priorities where review_for_date = ?
                         order by priority_rank limit 5""", [d]).fetchall()
    b = briefing.build(str(d), built_fixture["warehouse"])
    assert b["verified"], b["problems"]
    for (zone,) in top:
        assert zone in b["markdown"]
    assert len(b["recommendations"]) == len(top)


def test_briefing_on_latest_date_runs(built_fixture):
    from dispatch_review import briefing

    b = briefing.build(None, built_fixture["warehouse"])
    assert b["verified"], b["problems"]
    assert b["markdown"].startswith("# 8 AM Dispatch Review")


def test_briefing_with_more_flags_than_listed_is_verified(built_fixture, monkeypatch):
    """The 'N more flagged problems' line is derived (flagged - listed). Found on real data, where a
    date had 453 flags; the fixture never has more than five, so the list is shortened to one."""
    from dispatch_review import briefing

    con = sqlguard.agent_connection(str(built_fixture["warehouse"]))
    d, n = con.execute("""select review_for_date, count(*) as n from reporting.rpt_daily_priorities
                          group by 1 order by n desc, 1 limit 1""").fetchone()
    assert n >= 2, "fixture needs a date with at least two flags"
    monkeypatch.setattr(briefing, "TOP_N", 1)
    b = briefing.build(str(d), built_fixture["warehouse"])
    assert b["verified"], b["problems"]
    assert f"{n - 1} more flagged problems" in b["markdown"]

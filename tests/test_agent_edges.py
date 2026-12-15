"""The agent's guard rails one by one: each SQL rejection, each tool argument check, and each way
the Claude loop can end (refusal, length limit, plain text, tool error, API failure, too many turns)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import anthropic
import httpx2 as httpx
import pytest

from dispatch_review.agent import core, llm, planner, sqlguard
from dispatch_review.agent.tools import Toolbox, ToolError


# ---- SQL guard -----------------------------------------------------------------------------------
@pytest.mark.parametrize("sql,reason", [
    ("  ", "empty query"),
    ("select (", "could not parse"),
    ("select 1; select 2", "only one statement"),
    ("describe marts.dim_zone", "only SELECT queries"),
    ("with a as (delete from marts.dim_zone returning *) select * from a", "DELETE is not allowed"),
    ("select * from read_parquet('x')", "reading files"),
    ("select getenv('HOME') from marts.dim_zone", "function getenv"),
    ("select json_extract('{}', '$.a') from marts.dim_zone", "function JSON_EXTRACT"),
    ("select * from range(10)", "table functions"),
    ("select * from c.marts.dim_zone", "catalog-qualified"),
    ("select * from dim_zone", "unknown table 'dim_zone'"),
    ("select * from staging.stg_trips", "staging.stg_trips is not available"),
    ("select 1", "at least one reporting table"),
])
def test_sqlguard_reasons(sql, reason):
    with pytest.raises(sqlguard.SqlRejected, match=reason):
        sqlguard.validate(sql)


def test_sqlguard_allows_ctes():
    v = sqlguard.validate("with t as (select * from marts.dim_zone) select * from t")
    assert v.tables == ["marts.dim_zone"]


def test_sqlguard_timeout(built_fixture):
    con = sqlguard.agent_connection(str(built_fixture["warehouse"]))
    slow = ("select count(*) from marts.fct_zone_hour a, marts.fct_zone_hour b, marts.fct_zone_hour c "
            "where a.n_requests + b.n_requests + c.n_requests = -1")
    try:
        with pytest.raises(sqlguard.SqlRejected, match="ran longer than"):
            sqlguard.run(con, slow, timeout_s=0.05)
    finally:
        con.close()


# ---- tools ---------------------------------------------------------------------------------------
@pytest.fixture
def tb(built_fixture):
    con = sqlguard.agent_connection(str(built_fixture["warehouse"]))
    yield Toolbox(con)
    con.close()   # an open agent connection blocks other configurations on the same file


def test_find_zone(tb):
    z = tb.zones()[0]
    r = tb.call("find_zone", {"name": z["zone_name"]})
    assert r.rows[0]["location_id"] == z["location_id"]
    assert tb.find_zone("qqqqzzzz xxyy").note.startswith("no zone name is close")
    with pytest.raises(ToolError, match="give a zone name"):
        tb.find_zone("?!")


@pytest.mark.parametrize("name,args,reason", [
    ("no_such_tool", {}, "unknown tool"),
    ("find_zone", {"name": "x", "extra": 1}, "unexpected arguments: extra"),
    ("find_zone", {}, "missing arguments: name"),
    ("top_priorities", {"n": "five"}, "n must be an integer"),
    ("top_priorities", {"n": True}, "n must be an integer"),
    ("top_priorities", {"n": 50}, "between 1 and 20"),
    ("top_priorities", {"review_date": "yesterday"}, "review_date must be a date"),
    ("top_priorities", {"review_date": "1999-01-01"}, "outside the data"),
    ("explain_problem", {"review_date": "2026-01-01", "location_id": 99999, "daypart": "am_peak"}, "no taxi zone"),
    ("explain_problem", {"review_date": "2026-01-01", "location_id": 1, "daypart": "brunch"}, "daypart must be one of"),
    ("zone_trend", {"location_id": 1, "start_date": "2026-02-01", "end_date": "2026-01-01"}, "end_date is before"),
    ("zone_trend", {"location_id": 1, "start_date": "2025-01-01", "end_date": "2026-01-01"}, "at most 120 days"),
    ("city_summary", {"start_date": "2026-02-01", "end_date": "2026-01-01"}, "end_date is before"),
    ("run_sql", {"query": "select * from staging.stg_trips"}, "SQL rejected"),
])
def test_tool_argument_checks(tb, name, args, reason):
    with pytest.raises(ToolError, match=reason):
        tb.call(name, args)


def test_tools_note_empty_results(tb):
    z = tb.zones()[0]["location_id"]
    first = tb.coverage()["first_date"]
    assert "no trips for" in tb.call("zone_trend", {"location_id": z, "start_date": "2001-01-01",
                                                    "end_date": "2001-02-01"}).note
    assert tb.call("city_summary", {"start_date": "2001-01-01", "end_date": "2001-01-02"}).note.startswith("no trips")
    r = tb.call("zone_trend", {"location_id": str(z), "start_date": str(first), "end_date": str(first), "daypart": "am_peak"})
    assert r.args["daypart"] == "am_peak" and r.args["location_id"] == z


def test_top_priorities_without_review_dates(tb, monkeypatch):
    monkeypatch.setattr(tb, "coverage", lambda: {"last_review_date": None})
    with pytest.raises(ToolError, match="no review dates"):
        tb.top_priorities()


# ---- Claude loop ---------------------------------------------------------------------------------
def _client(*responses):
    it = iter(responses)

    def create(**kw):
        r = next(it)
        if isinstance(r, Exception):
            raise r
        return r
    return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))


def _resp(stop, *blocks):
    return SimpleNamespace(stop_reason=stop, content=list(blocks))


def _tool(name, args, i="t1"):
    return SimpleNamespace(type="tool_use", id=i, name=name, input=args)


def test_loop_endings(tb):
    final, _ = llm.run("q", tb, client=_client(_resp("refusal")))
    assert final["refused"] and "can't help" in final["answer"]
    final, _ = llm.run("q", tb, client=_client(_resp("max_tokens")))
    assert final["refused"] and "length limit" in final["answer"]
    final, _ = llm.run("q", tb, client=_client(_resp("end_turn", SimpleNamespace(type="text", text=" Hello. "))))
    assert final == {"answer": "Hello.", "refused": False, "recommendations": []}


def test_loop_returns_tool_errors_to_the_model(tb):
    final, messages = llm.run("q", tb, client=_client(
        _resp("tool_use", _tool("top_priorities", {"n": 99})),
        _resp("tool_use", _tool("submit_answer", {"answer": "x", "refused": False, "recommendations": []}, "t2"))))
    err = messages[2]["content"][0]
    assert err["is_error"] and "between 1 and 20" in err["content"]
    assert final["answer"] == "x"


def test_loop_runs_out_of_turns(tb):
    calls = [_resp("tool_use", _tool("data_coverage", {}, f"t{i}")) for i in range(llm.MAX_TURNS)]
    final, _ = llm.run("q", tb, client=_client(*calls))
    assert final["refused"] and "ran out of steps" in final["answer"]
    assert len(tb.calls) == llm.MAX_TURNS


def test_feedback_goes_after_the_last_message(tb):
    done = _resp("end_turn", SimpleNamespace(type="text", text="ok"))
    hist = [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": "r"}]}]
    _, m = llm.run("q", tb, client=_client(done), feedback="fix it", history=hist)
    assert m[0]["content"][-1] == {"type": "text", "text": "fix it"}
    hist = [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}]
    _, m = llm.run("q", tb, client=_client(done), feedback="fix it", history=hist)
    assert m[2] == {"role": "user", "content": "fix it"}


_REQ = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


@pytest.mark.parametrize("exc,reason", [
    (anthropic.APIConnectionError(request=_REQ), "could not reach the API"),
    (anthropic.AuthenticationError("no", response=httpx.Response(401, request=_REQ), body=None), "no valid API credential"),
    (anthropic.InternalServerError("boom", response=httpx.Response(500, request=_REQ), body=None), "API error 500"),
])
def test_api_failures_become_unavailable(tb, exc, reason):
    with pytest.raises(llm.LLMUnavailable, match=reason):
        llm.run("q", tb, client=_client(exc))


def test_client_is_built_from_the_sdk(monkeypatch):
    monkeypatch.setattr(anthropic, "Anthropic", lambda: "client")
    assert llm._client() == "client"


def test_malformed_submission_is_cleaned():
    out = llm._clean({"answer": 3, "refused": 1, "recommendations": [
        {"review_date": "2026-01-05T00:00", "location_id": "7", "daypart": "am_peak", "driver": "supply"},
        {"review_date": "2026-01-05"}, "nonsense"]})
    assert out["answer"] == "" and out["refused"] is True
    assert out["recommendations"][0] == {"review_date": "2026-01-05", "location_id": 7, "daypart": "am_peak", "driver": "supply"}
    assert [r["driver"] for r in out["recommendations"][1:]] == ["malformed", "malformed"]
    assert llm._clean({"recommendations": "x"})["recommendations"] == []


# ---- agent wrapper and command line --------------------------------------------------------------
def test_offline_answer_with_an_invented_figure_is_withheld(built_fixture, monkeypatch):
    agent = core.Agent(built_fixture["warehouse"])
    fake = SimpleNamespace(text="The mean wait was 987.6 minutes.", refused=False, refusal_reason=None, recommendations=[])
    monkeypatch.setattr(planner, "answer", lambda q, tb: fake)
    ans = agent.ask("How long were waits?")
    agent.con.close()
    assert ans.withheld and ans.text.startswith(core.WITHHELD)
    d = ans.to_dict()
    assert d["withheld"] and not d["verified"] and d["problems"]
    json.dumps(d)


def test_agent_command_line(built_fixture, monkeypatch, capsys):
    monkeypatch.setenv("DR_WAREHOUSE", str(built_fixture["warehouse"]))
    core.main(["What data do you have?", "--provider", "offline", "--show-evidence"])
    out = capsys.readouterr().out
    assert "covers" in out and "[E1] data_coverage" in out
    fake = SimpleNamespace(text="It was 987.6 minutes.", refused=False, refusal_reason=None, recommendations=[])
    monkeypatch.setattr(planner, "answer", lambda q, tb: fake)
    core.main(["How long?", "--provider", "offline"])
    assert "[withheld:" in capsys.readouterr().out

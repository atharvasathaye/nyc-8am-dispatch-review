"""The late-pickup assistant's less common answers: weeks or zones not in the results, a reversal
to report, a week with no picks, a template that fails its own number check, and the evals' failure
reporting."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pandas as pd
import pytest

from dispatch_review.reliability import assistant as A
from dispatch_review.reliability import assistant_evals


@pytest.fixture
def res(reliability_fixture):
    return A.Results(reliability_fixture["out"])


def test_weeks_and_zones_outside_the_results(res):
    a = A.Assistant(res)
    ans = a.ask("What happened city-wide in the week of 1999-01-04?")
    assert ans.route == "not_found" and "no city figures for the week of 1999-01-04" in ans.text
    zone = res.zones["zone_name"].iloc[0]
    ans = a.ask(f"How did {zone} do in the week of 1999-01-04?")
    assert ans.route == "not_found" and "no figures for that week" in ans.text
    d = ans.to_dict()
    assert d["refused"] and d["route"] == "not_found" and d["sources"] == []


def test_strongest_reversal_is_reported(res):
    zone = int(res.zones.index[0])
    res.R["challenge_zone_weeks"]["strongest_reversal"] = [{"zone": zone, "raw_change": 0.03, "within": -0.01, "mix": 0.04}]
    ans = A.Assistant(res).ask("What did the reversal search find?")
    assert f"The strongest reversal was {res.zones.loc[zone, 'zone_name']}" in ans.text and not ans.unsupported


def test_week_with_no_picks(res, monkeypatch):
    week = res.weeks[-1]
    monkeypatch.setattr(res, "top_five", lambda w: A.Evidence("P:x", "top_five", {}, {"n_picked": 0}, {}))
    ans = A.Assistant(res).ask("Which five zones should we investigate this week?")
    assert f"For the week of {pd.Timestamp(week).date()} the ranking assigned no investigation" in ans.text


def test_late_share_question_goes_to_the_city_week(res):
    ans = A.Assistant(res).ask("What was the late share?")
    assert ans.route == "city_week" and not ans.unsupported


def test_template_that_fails_its_number_check_is_not_shown(res, monkeypatch):
    monkeypatch.setattr(A, "verify", lambda text, ev, q=None: (3, ["12.3"]))
    ans = A.Assistant(res).ask("What counts as late?")
    assert ans.text.startswith("I couldn't back every number") and "Sources:" in ans.text


def test_unfinished_claude_draft_keeps_the_template(res):
    client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: SimpleNamespace(stop_reason="max_tokens", content=[])))
    ans = A.Assistant(res, provider="claude", client=client).ask("What counts as late?")
    assert ans.provider == "template" and "600 seconds" in ans.text


def test_assistant_command_line(reliability_fixture, capsys):
    assert A.main(["What counts as late?", "--results", str(reliability_fixture["out"])]) == 0
    assert "600 seconds" in capsys.readouterr().out


def test_eval_failures_are_reported(reliability_fixture, monkeypatch, tmp_path, capsys):
    cases = {"version": "t", "cases": [
        {"id": "a", "tag": "plain", "question": "q", "route": "city_week", "refused": False, "facts": ["1/0", "'zz'"]}]}
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases))
    monkeypatch.setattr(assistant_evals, "CASES", path)

    class Wrong:
        def __init__(self, *a):
            pass

        def ask(self, q):
            return SimpleNamespace(route="refuse", refused=True, unsupported=["9.9"], sources=[], text="no",
                                   checked_numbers=1, provider="template")
    monkeypatch.setattr(assistant_evals, "Assistant", Wrong)
    res = assistant_evals.run(reliability_fixture["out"])
    probs = res["failures"][0]["problems"]
    assert "route refuse != city_week" in probs and "refused True != False" in probs
    assert "unsupported numbers ['9.9']" in probs
    assert any(p.startswith("fact 1/0 not computable") for p in probs) and "missing fact 'zz'" in probs
    out = tmp_path / "o" / "eval.json"
    assert assistant_evals.main(["--results", str(reliability_fixture["out"]), "--out", str(out)]) == 1
    assert " FAIL a q" in capsys.readouterr().out and out.exists()


def test_answer_without_sources_is_a_failure(reliability_fixture, monkeypatch, tmp_path):
    path = tmp_path / "cases.json"
    path.write_text(json.dumps({"version": "t", "cases": [
        {"id": "b", "tag": "plain", "question": "q", "route": "x", "refused": False, "facts": []}]}))
    monkeypatch.setattr(assistant_evals, "CASES", path)
    monkeypatch.setattr(assistant_evals, "Assistant", lambda *a: SimpleNamespace(ask=lambda q: SimpleNamespace(
        route="x", refused=False, unsupported=[], sources=[], text="", checked_numbers=0, provider="t")))
    assert assistant_evals.run(reliability_fixture["out"])["failures"][0]["problems"] == ["no sources cited"]

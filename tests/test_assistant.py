"""The late-pickup assistant: the versioned evals pass on the synthetic results, the verifier
catches fabricated numbers, and a Claude draft that invents a number falls back to the template."""
from types import SimpleNamespace

from dispatch_review.reliability import assistant_evals
from dispatch_review.reliability.assistant import Assistant, Results


def test_versioned_evals_pass(reliability_fixture):
    res = assistant_evals.run(reliability_fixture["out"])
    assert res["cases"] >= 40
    assert res["passed"] == res["cases"], res["failures"]
    assert res["adversarial_flagged"] == "5/5"


class FakeClient:
    def __init__(self, text):
        self.messages = SimpleNamespace(create=lambda **kw: SimpleNamespace(
            stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)]))


def test_claude_draft_with_invented_number_falls_back(reliability_fixture):
    r = Results(reliability_fixture["out"])
    a = Assistant(r, provider="claude", client=FakeClient("The late share rose 9.9 points, mostly from ride mix."))
    ans = a.ask("What happened city-wide this week?")
    assert ans.provider.startswith("template") and "9.9" not in ans.text and not ans.unsupported


def test_claude_draft_using_only_evidence_is_shown(reliability_fixture):
    r = Results(reliability_fixture["out"])
    t = Assistant(r).ask("What counts as late?")
    a = Assistant(r, provider="claude", client=FakeClient("Late means a wait over 600 seconds; 600 itself is on time."))
    ans = a.ask("What counts as late?")
    assert ans.provider == "claude" and ans.sources == t.sources


def test_unavailable_claude_falls_back(reliability_fixture):
    class Broken:
        @property
        def messages(self):
            raise RuntimeError("no network")
    ans = Assistant(Results(reliability_fixture["out"]), provider="claude", client=Broken()).ask("How many duplicates were dropped?")
    assert ans.provider == "template" and not ans.unsupported and ans.sources


def test_zone_found_by_its_distinctive_first_word():
    from types import SimpleNamespace

    import pandas as pd

    from dispatch_review.reliability.assistant import Results
    zones = pd.DataFrame({"zone_name": ["LaGuardia Airport", "JFK Airport", "Midtown Center", "Midtown East"]},
                         index=[138, 132, 161, 162])
    fake = SimpleNamespace(zones=zones)
    assert Results.find_zone(fake, "How did LaGuardia do last week?") == 138
    assert Results.find_zone(fake, "How did Midtown do?") is None   # two zones start with it

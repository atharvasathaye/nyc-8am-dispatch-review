"""Agent entry point: route a question, collect evidence, verify the answer.

    python -m dispatch_review.agent "What should we investigate first this morning?"
    python -m dispatch_review.agent --provider claude "Why is number 2 on the list?"
"""
from __future__ import annotations

import argparse
import os
import time
from dataclasses import dataclass, field

from .. import config as cfg
from . import planner, sqlguard
from .tools import ACTIONS, DRIVER_LABELS, Toolbox, ToolResult
from .verify import Verification, verify


@dataclass
class AgentAnswer:
    question: str
    text: str
    provider: str
    refused: bool = False
    refusal_reason: str | None = None
    recommendations: list[dict] = field(default_factory=list)
    evidence: list[ToolResult] = field(default_factory=list)
    verification: Verification | None = None
    withheld: bool = False
    seconds: float = 0.0

    @property
    def tools_used(self) -> list[str]:
        return [e.tool for e in self.evidence]

    def to_dict(self) -> dict:
        return {"question": self.question, "answer": self.text, "provider": self.provider, "refused": self.refused,
                "withheld": self.withheld, "recommendations": self.recommendations, "tools": self.tools_used,
                "verified": bool(self.verification and self.verification.ok),
                "problems": self.verification.problems() if self.verification else [],
                "seconds": round(self.seconds, 3)}


WITHHELD = "I couldn't back every figure in my draft with the data, so I'm not showing it. Problems: "


class Agent:
    def __init__(self, warehouse: str | None = None, provider: str = "offline", client=None):
        self.path = str(warehouse or cfg.WAREHOUSE_PATH)
        self.con = sqlguard.agent_connection(self.path)
        self.provider = provider
        self.client = client
        self._zone_names: list[str] | None = None
        self.fallback_reason: str | None = None

    def zone_names(self) -> list[str]:
        if self._zone_names is None:
            self._zone_names = [z["zone_name"] for z in Toolbox(self.con).zones()]
        return self._zone_names

    def ask(self, question: str) -> AgentAnswer:
        t0 = time.perf_counter()
        tb = Toolbox(self.con)
        ans = None
        if self.provider == "claude":
            from .llm import LLMUnavailable
            try:
                ans = self._ask_claude(question, tb)
            except LLMUnavailable as e:
                self.fallback_reason = str(e)
                tb = Toolbox(self.con)
        if ans is None:
            d = planner.answer(question, tb)
            provider = "offline" if self.provider == "offline" else "offline (Claude unavailable)"
            ans = AgentAnswer(question, d.text, provider, d.refused, d.refusal_reason, d.recommendations, tb.calls)
            ans.verification = verify(ans.text, tb.calls, question, self.zone_names(), ans.recommendations)
            if not ans.verification.ok:
                ans.withheld = True
                ans.text = WITHHELD + "; ".join(ans.verification.problems())
        ans.seconds = time.perf_counter() - t0
        return ans

    def _ask_claude(self, question: str, tb: Toolbox) -> AgentAnswer:
        from . import llm

        final, messages = llm.run(question, tb, client=self.client)
        v = verify(final["answer"], tb.calls, question, self.zone_names(), final["recommendations"])
        if not v.ok:
            # One chance to correct itself, with the specific problems named.
            fb = ("The answer did not pass verification: " + "; ".join(v.problems())
                  + ". Use only figures from tool results, call tools again if needed, then call submit_answer.")
            final, messages = llm.run(question, tb, client=self.client, feedback=fb, history=messages)
            v = verify(final["answer"], tb.calls, question, self.zone_names(), final["recommendations"])
        text = final["answer"]
        recs = final.get("recommendations") or []
        if v.ok and recs:
            text += "\n\nPlaybook: " + " ".join(f"{DRIVER_LABELS.get(r['driver'], r['driver'])}: {ACTIONS.get(r['driver'], '')}"
                                                for r in recs if r.get("driver") in ACTIONS)
        ans = AgentAnswer(question, text, "claude", bool(final.get("refused")), None, recs, tb.calls, v, withheld=not v.ok)
        if not v.ok:
            ans.text = WITHHELD + "; ".join(v.problems())
        return ans


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("question")
    ap.add_argument("--provider", choices=["offline", "claude"],
                    default="claude" if os.environ.get("ANTHROPIC_API_KEY") else "offline")
    ap.add_argument("--show-evidence", action="store_true")
    a = ap.parse_args(argv)
    ans = Agent(provider=a.provider).ask(a.question)
    print(ans.text)
    if ans.withheld:
        print("\n[withheld: " + "; ".join(ans.verification.problems()) + "]")
    if a.show_evidence:
        for e in ans.evidence:
            print(f"\n[{e.evidence_id}] {e.tool} {e.args} -> {len(e.rows)} rows {e.note}")


if __name__ == "__main__":
    main()

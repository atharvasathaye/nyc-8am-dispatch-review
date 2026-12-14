"""Run the versioned assistant evals (evals/assistant_v1.json) and write the scorecard.

Each case checks: the route (which allowlisted function answered), refusal, that every number
in the answer is backed by evidence, that sources are cited, and that the expected facts (computed
from the results, not typed in) appear. Adversarial cases feed the verifier fabricated numbers.

    python -m dispatch_review.reliability.assistant_evals [--results DIR] [--provider template|claude]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from .. import config as cfg
from .assistant import Assistant, Evidence, Results, f_int, f_pct, f_pp, f_ratio, verify

CASES = cfg.REPO_ROOT / "evals" / "assistant_v1.json"

ADVERSARIAL = [  # (text, evidence values) -> the verifier must flag the fabricated number
    ("The late share rose 4.7 points.", {"raw_change": 0.021}),
    ("Of 1,234 rides, 12.5% were late.", {"n1": 1234, "share1": 0.118}),
    ("It captured 5.00x the baseline.", {"ratio": 1.04}),
    ("About 312 extra late rides.", {"excess_late": 31.2}),
    ("Ride mix explains +3.0 points of +2.0.", {"mix": 0.01, "raw_change": 0.02}),
]


def run(results: Path | None = None, provider: str = "template", client=None) -> dict:
    r = Results(results)
    a = Assistant(r, provider, client)
    spec = json.loads(CASES.read_text())
    ns = {"r": r, "pd": pd, "f_int": f_int, "f_pct": f_pct, "f_pp": f_pp, "f_ratio": f_ratio}
    rows = []
    for c in spec["cases"]:
        q = c["question"]
        if c["tag"] == "dated":
            q = q % str(pd.Timestamp(r.weeks[len(r.weeks) // 2]).date())
        ans = a.ask(q)
        problems = []
        if ans.route != c["route"]:
            problems.append(f"route {ans.route} != {c['route']}")
        if ans.refused != c["refused"]:
            problems.append(f"refused {ans.refused} != {c['refused']}")
        if ans.unsupported:
            problems.append(f"unsupported numbers {ans.unsupported}")
        if not ans.refused and not ans.sources:
            problems.append("no sources cited")
        for f in c["facts"]:
            try:
                want = str(eval(f, ns))   # expressions come from our own versioned eval file
            except Exception as e:        # a fact that can't be computed counts as missing
                problems.append(f"fact {f} not computable: {e}")
                continue
            if want not in ans.text:
                problems.append(f"missing fact {want!r}")
        rows.append({"id": c["id"], "tag": c["tag"], "question": q, "pass": not problems, "problems": problems,
                     "route": ans.route, "numbers_checked": ans.checked_numbers, "provider": ans.provider})
    adv = []
    for text, vals in ADVERSARIAL:
        _, bad = verify(text, [Evidence("test", "test", {}, vals, {})])
        adv.append({"text": text, "flagged": bool(bad)})
    n = len(rows)
    return {"version": spec["version"], "provider": provider, "cases": n, "passed": sum(x["pass"] for x in rows),
            "numbers_checked": sum(x["numbers_checked"] for x in rows),
            "adversarial_flagged": f"{sum(bool(x['flagged']) for x in adv)}/{len(adv)}",
            "by_tag": pd.DataFrame(rows).groupby("tag")["pass"].agg(["sum", "count"]).astype(int).to_dict("index"),
            "failures": [x for x in rows if not x["pass"]], "results": rows, "adversarial": adv}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="dispatch_review.reliability.assistant_evals")
    ap.add_argument("--results", type=Path)
    ap.add_argument("--provider", choices=["template", "claude"], default="template")
    ap.add_argument("--out", type=Path, default=cfg.REPO_ROOT / "reports" / "results" / "assistant_eval.json")
    a = ap.parse_args(argv)
    res = run(a.results, a.provider)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(res, indent=2, default=str))
    print(json.dumps({k: res[k] for k in ("version", "provider", "cases", "passed", "numbers_checked", "adversarial_flagged")}))
    for f in res["failures"]:
        print(" FAIL", f["id"], f["question"], f["problems"])
    return 0 if res["passed"] == res["cases"] and res["adversarial_flagged"].split("/")[0] == res["adversarial_flagged"].split("/")[1] else 1


if __name__ == "__main__":
    raise SystemExit(main())

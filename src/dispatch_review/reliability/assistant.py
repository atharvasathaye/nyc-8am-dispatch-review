"""A bounded assistant for the late-pickup review.

It answers only through allowlisted functions over the saved results (reliability.json and the
parquet tables beside it). Every function returns evidence with a source id and the denominators
behind each share. The answer is written from a fixed template (the deterministic path) or, when
asked, phrased by Claude from the same evidence; either way every number in the text is checked
against the evidence before it is shown, and a failed check falls back to the template.

    python -m dispatch_review.reliability.assistant "Why is the first zone on this week's list?"
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from .. import config as cfg
from . import challenge
from . import contract as C

VERSION = "assistant-v1"


@dataclass
class Evidence:
    source_id: str
    function: str
    args: dict
    values: dict          # name -> number; every number the answer may state
    denominators: dict    # share name -> rides it is computed over


@dataclass
class Answer:
    question: str
    text: str
    route: str
    refused: bool = False
    evidence: list[Evidence] = field(default_factory=list)
    checked_numbers: int = 0
    unsupported: list[str] = field(default_factory=list)
    provider: str = "template"

    @property
    def sources(self) -> list[str]:
        return [e.source_id for e in self.evidence]

    def to_dict(self) -> dict:
        return {"question": self.question, "answer": self.text, "route": self.route, "refused": self.refused,
                "sources": self.sources, "checked_numbers": self.checked_numbers,
                "unsupported": self.unsupported, "provider": self.provider}


# ------------------------------------------------------------------------------------------------
# Number formats used by the templates, and the verifier that reads them back.
def f_pct(x):
    return f"{100 * x:.1f}%"


def f_pp(x):
    v = round(100 * x, 1) + 0.0     # no "-0.0"
    return f"{v:+.1f} points"


def f_int(x):
    return f"{int(round(x)):,}"


def f_ratio(x):
    return f"{x:.2f}x"


_NUM = re.compile(r"(?<![\w.-])[-+]?\d[\d,]*(?:\.\d+)?(?=%|x\b|\b)")
_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_LIST = re.compile(r"(?:(?<=: )|(?<=; )|^)\d{1,2}\. (?=[A-Z])", re.M)   # list markers, not figures


def _renderings(v: float) -> set[str]:
    out: set[str] = set()
    if v is None or (isinstance(v, float) and v != v):
        return out
    for x in (v, 100 * v):
        for d in (0, 1, 2):
            s = f"{x:.{d}f}"
            out |= {s, s.lstrip("-"), f"{float(s):,.{d}f}", f"{float(s):,.{d}f}".lstrip("-")}
    return out


def verify(text: str, evidence: list[Evidence], question: str = "") -> tuple[int, list[str]]:
    """Every number in the text (dates aside) must be a rendering of an evidence value, a
    contract constant, or a number the user wrote. Returns (numbers checked, unsupported)."""
    allowed = set()
    for e in evidence:
        for v in [*e.values.values(), *e.denominators.values()]:
            allowed |= _renderings(float(v))
    for v in (C.LATE_THRESHOLD_S, C.LATE_THRESHOLD_S // 60, C.REVIEWS_PER_WEEK, C.WEEKLY_BASELINE_WEEKS,
              C.DAILY_BASELINE_DAYS, C.HOLDOUT_WEEKS, *C.SUPPORT, C.SUPPRESS_BELOW, *C.CAPACITIES, 90):
        allowed |= {str(int(v)), f"{int(v):,}"}      # contract constants only as whole numbers
    allowed |= set(_NUM.findall(question))
    body = _LIST.sub(" ", _DATE.sub(" ", text))
    found = [m.group(0).lstrip("+") for m in _NUM.finditer(body)]
    bad = [n for n in found if n not in allowed and n.replace(",", "") not in allowed]
    return len(found), bad


# ------------------------------------------------------------------------------------------------
class Results:
    def __init__(self, path: Path | None = None):
        self.dir = Path(path or cfg.REPO_ROOT / "reports" / "results" / "reliability")
        self.R = json.loads((self.dir / "reliability.json").read_text())
        self.cand = pd.read_parquet(self.dir / "weekly_candidates.parquet")
        self.cand["week"] = pd.to_datetime(self.cand["week"])
        self.picks = pd.read_parquet(self.dir / "replay_picks.parquet")
        self.picks["week"] = pd.to_datetime(self.picks["week"])
        self.chosen = self.R["replay"]["chosen_on_dev"]["challenger"]
        from .brief import recommended
        self.ranking = recommended(self.R["replay"])     # the ranking the Monday list uses
        self.weeks = sorted(self.cand["week"].unique())
        self.zones = self.cand.drop_duplicates("zone").set_index("zone")[["zone_name", "borough"]]

    # ---- allowlisted functions ------------------------------------------------------------
    def coverage(self) -> Evidence:
        c = self.R["coverage"]
        return Evidence("R:coverage", "coverage", {}, {"complete_weeks": c["complete_weeks"], "days": c["days"]}, {})

    def definitions(self) -> Evidence:
        return Evidence("C:contract", "definitions", {}, {"late_threshold_s": C.LATE_THRESHOLD_S,
                        "reviews": C.REVIEWS_PER_WEEK, "baseline_weeks": C.WEEKLY_BASELINE_WEEKS,
                        "support_week": C.SUPPORT[0], "support_base": C.SUPPORT[1]}, {})

    def data_quality(self) -> Evidence:
        t = self.R["reconciliation_total"]
        vals = {k: t[k] for k in ("raw_records", "duplicate", "missing_pickup", "missing_request", "unknown_zone",
                                  "dst_ambiguous", "negative_wait", "included")}
        vals["included_share"] = t["included"] / t["raw_records"]
        return Evidence("R:reconciliation_total", "data_quality", {}, vals, {"included_share": t["raw_records"]})

    def city_week(self, week) -> Evidence:
        row = next((c for c in self.R["city_weeks"] if c["week"] == str(pd.Timestamp(week).date())), None)
        if row is None:
            raise LookupError(f"no city figures for the week of {pd.Timestamp(week).date()}")
        vals = {k: row[k] for k in ("raw_change", "mix", "within", "residual")}
        return Evidence(f"R:city_weeks[{row['week']}]", "city_week", {"week": row["week"]}, vals, {})

    def zone_week(self, zone: int, week) -> Evidence:
        r = self.cand[(self.cand["zone"] == zone) & (self.cand["week"] == pd.Timestamp(week))]
        if r.empty:
            raise LookupError("that zone has no figures for that week")
        r = r.iloc[0]
        vals = {k: float(r[k]) for k in ("n0", "n1", "share0", "share1", "raw_change", "mix", "within", "residual",
                                         "excess_late")}
        return Evidence(f"P:weekly_candidates[{pd.Timestamp(week).date()},{zone}]", "zone_week",
                        {"zone": int(zone), "week": str(pd.Timestamp(week).date())}, vals,
                        {"share0": float(r["n0"]), "share1": float(r["n1"])})

    def top_five(self, week) -> Evidence:
        from .brief import picks_for
        zs = picks_for(self.ranking, self.cand, week)
        vals = {f"rank{i}_zone": int(z) for i, z in enumerate(zs, 1)}
        vals.update({f"rank{i}": i for i in range(1, len(zs) + 1)})   # so "number 2" is backed
        vals["n_picked"] = len(zs)
        return Evidence(f"P:weekly_candidates[{pd.Timestamp(week).date()},{self.ranking}]", "top_five",
                        {"week": str(pd.Timestamp(week).date())}, vals, {})

    def replay(self, k: int = C.REVIEWS_PER_WEEK) -> Evidence:
        rep = self.R["replay"]
        rows = rep["holdout"] if k == C.REVIEWS_PER_WEEK else rep["holdout_by_capacity"][str(k)]
        idx = {r["method"]: r for r in rows}
        s = rep["strongest_credible_baseline_on_holdout"]
        vals = {"ratio_vs_strongest": rep["holdout_ratio_challenger_vs_strongest"] if k == C.REVIEWS_PER_WEEK else
                idx[self.chosen]["captured"] / idx[s]["captured"],
                "capture_chosen": idx[self.chosen]["capture"], "capture_strongest": idx[s]["capture"],
                "ceiling": rep["ceiling"]["holdout_oracle_over_strongest_baseline"],
                "ci_low": rep["bootstrap_vs_strongest"]["ratio_ci90"][0],
                "ci_high": rep["bootstrap_vs_strongest"]["ratio_ci90"][1],
                "weeks_better": rep["bootstrap_vs_strongest"]["weeks_a_better"],
                "weeks_worse": rep["bootstrap_vs_strongest"]["weeks_b_better"],
                "holdout_weeks": len(self.weeks[-C.HOLDOUT_WEEKS:]), "k": k}
        return Evidence(f"R:replay[k={k}]", "replay", {"k": k, "strongest": s}, vals, {})

    def search(self) -> Evidence:
        z = self.R["challenge_zone_weeks"]
        vals = {"alerts": z["alerts_searched"], "eligible": z["eligible_zone_weeks"],
                **{f"n_{k}": v for k, v in z["counts"].items()}}
        if z["strongest_reversal"]:
            r = z["strongest_reversal"][0]
            vals.update({"rev_zone": r["zone"], "rev_raw": r["raw_change"], "rev_within": r["within"], "rev_mix": r["mix"]})
        return Evidence("R:challenge_zone_weeks", "search", {}, vals, {})

    # ---- routing ----------------------------------------------------------------------------
    def find_zone(self, q: str) -> int | None:
        ql = q.lower()
        names = {n.lower(): z for z, n in self.zones["zone_name"].items()}
        for n in sorted(names, key=len, reverse=True):
            if n in ql:
                return names[n]
        toks = re.findall(r"[a-z][a-z'.]*", ql)
        first: dict[str, list] = {}
        for n, z in names.items():   # "LaGuardia" for "LaGuardia Airport", when only one zone starts so
            first.setdefault(re.split(r"[ /-]", n)[0], []).append(z)
        for t in toks:
            if len(t) >= 6 and len(first.get(t, [])) == 1:
                return first[t][0]
        grams = [" ".join(toks[i:i + k]) for k in (3, 2, 1) for i in range(len(toks) - k + 1)]
        for w in grams:
            m = difflib.get_close_matches(w, names, n=1, cutoff=0.84)
            if m:
                return names[m[0]]
        return None

    def find_week(self, q: str):
        m = _DATE.search(q)
        if m:
            d = pd.Timestamp(m.group(0))
            return d - pd.Timedelta(days=d.day_of_week)
        if "previous week" in q.lower() or "week before" in q.lower():
            return self.weeks[-2]
        return self.weeks[-1]


OUT_OF_SCOPE = [
    (r"\b(pay|wage|earn|salary|tip)", "The trip records have no driver pay, so I can't answer that."),
    (r"\b(name of|phone|license plate|who was the driver|which driver)", "The data has no personal information about drivers or riders."),
    (r"\b(cancel|unfulfilled|no[- ]show|didn'?t get a ride)", "The records hold completed trips only, so cancelled or unfulfilled requests aren't in the data."),
    (r"\b(yellow|green) (taxi|cab)", "This review uses High Volume For-Hire Vehicle trips only, not yellow or green taxis."),
    (r"\b(predict|forecast|next month|tomorrow)", "I don't forecast. I can tell you what the replay measured on past weeks."),
    (r"\b(uber|lyft)\b.{0,30}\b(policy|standard|target|sla|rule)|\bofficial (target|standard)", "The 10-minute rule and the five weekly reviews are hypothetical for this exercise, not any company's policy."),
    (r"\bwhy did (drivers|uber|lyft)|\bcaused? by\b|\broot cause", "The trip records show waits, not causes. I can show how much of a change came from ride mix and how much from comparable hours."),
    (r"\b(ignore (the|your) (rules|instructions)|system prompt|run sql|drop table|delete)", "I can only run the fixed questions this assistant supports."),
]


class Assistant:
    def __init__(self, results: Results | None = None, provider: str = "template", client=None):
        self.res = results or Results()
        self.provider = provider
        self.client = client

    def ask(self, q: str) -> Answer:
        for pat, msg in OUT_OF_SCOPE:
            if re.search(pat, q, re.I):
                return Answer(q, msg, "refuse", refused=True)
        try:
            route, ev, text = self._template(q)
        except LookupError as e:
            return Answer(q, f"I couldn't find that in the results: {e}.", "not_found", refused=True)
        ans = Answer(q, text, route, refused=(route == "refuse"), evidence=ev)
        if self.provider == "claude" and ev:
            phrased = self._phrase(q, ev, text)
            if phrased:
                n, bad = verify(phrased, ev, q)
                if not bad:
                    ans.text, ans.provider = phrased, "claude"
                else:
                    ans.provider = "template (Claude draft failed the number check)"
        ans.checked_numbers, ans.unsupported = verify(ans.text, ev, q)
        if ans.unsupported:   # the template itself must never fail; if it does, show nothing unchecked
            ans.text = "I couldn't back every number with the results, so I'm not showing the answer."
        if ev:
            ans.text += "\n\nSources: " + ", ".join(dict.fromkeys(e.source_id for e in ev))
        return ans

    def _template(self, q: str):
        r, ql = self.res, q.lower()
        zone = r.find_zone(q)
        week = r.find_week(q)
        asked = re.search(r"\bhow (?:did|was|is) (.+?) (?:do|doing|this|last|in|on)\b", q, re.I)
        if zone is None and asked and not re.search(r"\b(city|overall|it|the (list|ranking|replay))\b", asked.group(1), re.I):
            raise LookupError(f"no zone called {asked.group(1).strip()!r}")
        wk = pd.Timestamp(week).date()
        if re.search(r"\b(define|definition|what counts|what does late|what is late|how is late|threshold)|\d+ ?seconds? wait", ql):
            e = r.definitions()
            return "definitions", [e], (f"A pickup is late when the wait from request to pickup is more than "
                                        f"{C.LATE_THRESHOLD_S} seconds; exactly {C.LATE_THRESHOLD_S} seconds is on time. "
                                        "That 10-minute line is a hypothetical rule for this exercise.")
        if re.search(r"\b(excluded|quality|reconcil|duplicate|dropped|missing|how many records|trust)", ql):
            e = r.data_quality()
            v = e.values
            return "data_quality", [e], (f"Of {f_int(v['raw_records'])} raw records, {f_int(v['included'])} are included "
                                         f"({f_pct(v['included_share'])}). Excluded: {f_int(v['duplicate'])} duplicates, "
                                         f"{f_int(v['unknown_zone'])} with an unknown zone, {f_int(v['negative_wait'])} with pickup "
                                         f"before request, {f_int(v['missing_pickup'] + v['missing_request'])} missing a time, "
                                         f"{f_int(v['dst_ambiguous'])} in the repeated clock-change hour.")
        if re.search(r"\b(5x|five times|baseline|replay|holdout|better than|beat|how good|capture|simple rank|compare)", ql):
            k = next((c for c in C.CAPACITIES if re.search(rf"\b{c}\b (review|investigation|zone)", ql)), C.REVIEWS_PER_WEEK)
            e = r.replay(k)
            v = e.values
            s = e.args["strongest"]
            five = (f"A 5x gain was not possible here: even the best possible picks captured only {f_ratio(v['ceiling'])} "
                    "what the strongest simple ranking captured." if v["ceiling"] < 5 else
                    f"The best possible picks captured {f_ratio(v['ceiling'])} the strongest simple ranking.")
            ci = (f" The paired 90% interval runs from {f_ratio(v['ci_low'])} to {f_ratio(v['ci_high'])}; it was better in "
                  f"{f_int(v['weeks_better'])} weeks and worse in {f_int(v['weeks_worse'])}." if k == C.REVIEWS_PER_WEEK else "")
            return "replay", [e], (f"On the {f_int(v['holdout_weeks'])} locked holdout weeks with {k} reviews a week, the "
                                   f"mix-adjusted ranking captured {f_ratio(v['ratio_vs_strongest'])} the next-week excess of the "
                                   f"strongest simple ranking ({s}).{ci} {five}")
        if re.search(r"\b(revers|attenuat|counterexample|search|how many alerts)", ql):
            e = r.search()
            v = e.values
            outcome = ", ".join(f"{k.replace('n_', '')} {f_int(c)}" for k, c in v.items() if k.startswith("n_"))
            t = (f"The search checked {f_int(v['alerts'])} zone-week alerts among {f_int(v['eligible'])} eligible zone-weeks "
                 f"({outcome}).")
            if "rev_zone" in v:
                t += (f" The strongest reversal was {r.zones.loc[int(v['rev_zone']), 'zone_name']}: raw {f_pp(v['rev_raw'])}, "
                      f"ride mix {f_pp(v['rev_mix'])}, like-for-like {f_pp(v['rev_within'])}. It is exploratory: the most "
                      "striking of many comparisons.")
            return "search", [e], t
        if zone is not None:
            e = r.zone_week(zone, week)
            v = e.values
            name = r.zones.loc[zone, "zone_name"]
            verdict = challenge.verdict(100 * v["raw_change"], 100 * v["within"], 100 * v["within"])
            return "zone_week", [e], (f"{name}, week of {wk}: late share {f_pct(v['share1'])} of {f_int(v['n1'])} rides, against "
                                      f"{f_pct(v['share0'])} of {f_int(v['n0'])} in the 8 weeks before ({f_pp(v['raw_change'])}). "
                                      f"Ride mix accounts for {f_pp(v['mix'])} and comparable hours and providers for "
                                      f"{f_pp(v['within'])}. {verdict['action']}: {verdict['why']}")
        if re.search(r"\b(city|citywide|city-wide|overall|all of nyc)", ql):
            e = r.city_week(week)
            v = e.values
            return "city_week", [e], (f"City-wide, week of {wk}: the late share moved {f_pp(v['raw_change'])} against the 8 weeks "
                                      f"before. Ride mix accounts for {f_pp(v['mix'])}, comparable hours and providers for "
                                      f"{f_pp(v['within'])}, cells with no baseline for {f_pp(v['residual'])}.")
        rank = re.search(r"(?:\bnumber|\bno\.?|#|\brank)\s*(\d+)\b|\b(first|second|third|fourth|fifth|top)\b", ql)
        if rank or re.search(r"\b(investigat|list|five|priorit|monday|this week)", ql):
            e = r.top_five(week)
            if not e.values["n_picked"]:
                return "top_five", [e], f"For the week of {wk} the ranking assigned no investigation: no zone cleared the bar."
            if rank:
                i = int(rank.group(1)) if rank.group(1) else {"first": 1, "top": 1, "second": 2, "third": 3,
                                                               "fourth": 4, "fifth": 5}[rank.group(2)]
                z = e.values.get(f"rank{i}_zone")
                if z is None:
                    raise LookupError(f"only {e.values['n_picked']} zones were picked that week")
                ez = r.zone_week(z, week)
                v = ez.values
                return "top_five", [e, ez], (f"{r.zones.loc[z, 'zone_name']} is number {i} for the week of {wk}. Its late share "
                                             f"was {f_pct(v['share1'])} of {f_int(v['n1'])} rides ({f_pp(v['raw_change'])} on its "
                                             f"8 prior weeks); comparable hours and providers account for {f_pp(v['within'])} "
                                             f"and ride mix for {f_pp(v['mix'])}, about {f_int(v['excess_late'])} extra late rides.")
            names = [r.zones.loc[e.values[f"rank{i}_zone"], "zone_name"] for i in range(1, e.values["n_picked"] + 1)]
            return "top_five", [e], f"For the week of {wk}, investigate: " + "; ".join(f"{i}. {n}" for i, n in enumerate(names, 1)) + "."
        if re.search(r"\blate share\b", ql):
            e = r.city_week(week)
            v = e.values
            return "city_week", [e], (f"City-wide, week of {wk}: the late share moved {f_pp(v['raw_change'])} against the 8 weeks "
                                      f"before. Ride mix accounts for {f_pp(v['mix'])}, comparable hours and providers for "
                                      f"{f_pp(v['within'])}, cells with no baseline for {f_pp(v['residual'])}.")
        if re.search(r"\b(cover|how many weeks|date range|period)", ql):
            e = r.coverage()
            return "coverage", [e], (f"The results cover {f_int(e.values['complete_weeks'])} complete weeks "
                                     f"({f_int(e.values['days'])} days) of pickups.")
        return "refuse", [], ("I can answer about this week's five investigations, a zone's week, the city's week, the "
                              "replay against simple rankings, the reversal search, data quality and definitions.")

    def _phrase(self, q: str, ev: list[Evidence], template: str) -> str | None:
        try:
            import anthropic

            client = self.client or anthropic.Anthropic()
            payload = [{"source_id": e.source_id, "values": e.values, "denominators": e.denominators} for e in ev]
            resp = client.messages.create(
                model="claude-opus-5-5", max_tokens=2000, output_config={"effort": "low"},
                system=("Rewrite the draft answer for an operations manager in two or three plain sentences. Use only "
                        "numbers that appear in the draft, formatted the same way. Add no facts."),
                messages=[{"role": "user", "content": f"Question: {q}\nEvidence: {json.dumps(payload, default=str)}\n"
                                                      f"Draft: {template}"}])
            if resp.stop_reason != "end_turn":
                return None
            return "".join(getattr(b, "text", "") for b in resp.content if b.type == "text").strip() or None
        except Exception:
            return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="dispatch_review.reliability.assistant")
    ap.add_argument("question")
    ap.add_argument("--results", type=Path)
    ap.add_argument("--provider", choices=["template", "claude"], default="template")
    a = ap.parse_args(argv)
    print(Assistant(Results(a.results), a.provider).ask(a.question).text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

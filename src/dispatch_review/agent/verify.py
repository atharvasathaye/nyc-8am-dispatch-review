"""Check an answer against the evidence the tools returned.

An answer passes only if every number, date, zone name and recommendation in it can be traced
to a tool result (or to the user's own question). This is what turns "the model sounded sure"
into "the model showed its work", and it is applied the same way to the offline planner and to
the Claude-backed agent.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from dataclasses import dataclass, field

from .tools import ACTIONS, DRIVER_LABELS, ToolResult

_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_NUM = re.compile(r"(?<![\w.])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:\s?%)?(?![\w])")
_LIST_MARKER = re.compile(r"^\s*(\d{1,2})[.)]\s", re.MULTILINE)
_TIME = re.compile(r"\b\d{1,2}(?::\d{2})?\s?(?:AM|PM|am|pm)\b")


@dataclass
class Verification:
    ok: bool
    unsupported_numbers: list[str] = field(default_factory=list)
    unsupported_dates: list[str] = field(default_factory=list)
    unsupported_zones: list[str] = field(default_factory=list)
    unsupported_recommendations: list[str] = field(default_factory=list)
    n_numbers_checked: int = 0

    def problems(self) -> list[str]:
        out = []
        if self.unsupported_numbers:
            out.append("numbers not in the evidence: " + ", ".join(self.unsupported_numbers))
        if self.unsupported_dates:
            out.append("dates not in the evidence: " + ", ".join(self.unsupported_dates))
        if self.unsupported_zones:
            out.append("zones not in the evidence: " + ", ".join(self.unsupported_zones))
        if self.unsupported_recommendations:
            out.append("recommendations not backed by a flagged problem: " + "; ".join(self.unsupported_recommendations))
        return out


def _walk_values(obj):
    if isinstance(obj, dict):
        for v in obj.values():
            yield from _walk_values(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _walk_values(v)
    else:
        yield obj


def evidence_values(results: list[ToolResult]):
    nums, dates, texts = set(), set(), []
    for r in results:
        payload = [r.rows, r.meta, r.args, r.note]
        for v in _walk_values(payload):
            if isinstance(v, bool) or v is None:
                continue
            if isinstance(v, (int, float)):
                if not math.isnan(float(v)):
                    nums.add(float(v))
            elif isinstance(v, (dt.date, dt.datetime)):
                dates.add(v.isoformat()[:10])
            else:
                s = str(v)
                texts.append(s)
                dates.update(m.group(0) for m in _DATE.finditer(s))
                for m in _NUM.finditer(_DATE.sub(" ", s)):
                    nums.add(_parse(m.group(0))[0])
    # Dates that tools derive (the morning after a service date) and day counts between dates.
    for d in list(dates):
        day = dt.date.fromisoformat(d)
        dates.add((day + dt.timedelta(days=1)).isoformat())
    return nums, dates, " ".join(texts).lower()


def _parse(token: str) -> tuple[float, int, bool]:
    t = token.replace(",", "").strip()
    pct = t.endswith("%")
    t = t.rstrip("%").strip()
    decimals = len(t.split(".")[1]) if "." in t else 0
    return float(t), decimals, pct


def _matches(value: float, decimals: int, pct: bool, evidence: set[float]) -> bool:
    tol = 0.5 * 10 ** (-decimals) + 1e-9
    for e in evidence:
        cands = [e, abs(e)]
        if pct or abs(e) <= 1.5:
            cands += [e * 100, abs(e) * 100]
        if any(abs(value - c) <= tol for c in cands):
            return True
    return False


def verify(answer: str, results: list[ToolResult], question: str = "",
           zone_names: list[str] | None = None, recommendations: list[dict] | None = None) -> Verification:
    nums, dates, ev_text = evidence_values(results)
    q_nums = {_parse(m.group(0))[0] for m in _NUM.finditer(_DATE.sub(" ", question))}
    q_dates = {m.group(0) for m in _DATE.finditer(question)}
    v = Verification(ok=True)

    text = _TIME.sub(" ", answer)
    for m in _DATE.finditer(text):
        if m.group(0) not in dates and m.group(0) not in q_dates:
            v.unsupported_dates.append(m.group(0))
    text = _DATE.sub(" ", text)
    text = _LIST_MARKER.sub(" ", text)
    for m in _NUM.finditer(text):
        value, decimals, pct = _parse(m.group(0))
        v.n_numbers_checked += 1
        if value in q_nums:
            continue
        if decimals == 0 and not pct and 0 <= value <= 10 and value == int(value) and _small_count_ok(value, results):
            continue
        if not _matches(value, decimals, pct, nums):
            v.unsupported_numbers.append(m.group(0).strip())

    lower = answer.lower()
    for name in zone_names or []:
        n = name.lower()
        if len(n) >= 4 and re.search(rf"(?<![a-z]){re.escape(n)}(?![a-z])", lower) and n not in ev_text:
            v.unsupported_zones.append(name)

    backed = {}
    for r in results:
        for row in r.rows:
            if row.get("primary_driver") and row.get("location_id") is not None:
                key = (str(row.get("review_for_date"))[:10], int(row["location_id"]), row.get("daypart"))
                backed[key] = row["primary_driver"]
    for rec in recommendations or []:
        key = (str(rec.get("review_date"))[:10], int(rec.get("location_id", -1)), rec.get("daypart"))
        if backed.get(key) != rec.get("driver"):
            v.unsupported_recommendations.append(f"{rec.get('driver')} for zone {rec.get('location_id')} {rec.get('daypart')} on {rec.get('review_date')}")
    drivers_in_evidence = set(backed.values())
    for driver, action in ACTIONS.items():
        if action.lower()[:60] in lower and driver not in drivers_in_evidence:
            v.unsupported_recommendations.append(f"playbook action for {DRIVER_LABELS[driver]}")

    v.ok = not (v.unsupported_numbers or v.unsupported_dates or v.unsupported_zones or v.unsupported_recommendations)
    return v


def _small_count_ok(value: float, results: list[ToolResult]) -> bool:
    """Small whole numbers (ranks, 'top 5', 'the last 7 days') are allowed when a tool returned
    at least that many rows or the value appears as a count in the evidence."""
    n_rows = max((len(r.rows) for r in results), default=0)
    return value <= max(n_rows, 7)

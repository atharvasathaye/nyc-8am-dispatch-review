"""Deterministic question router and answer writer (works with no API key).

It routes a question to one of a handful of intents, calls the same tools the Claude-backed
agent uses, and writes the answer only from the tool results. It is the default in CI and the
baseline the LLM agent is evaluated against.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

from .tools import ACTIONS, DAYPARTS, DRIVER_LABELS, Toolbox, ToolError

DAYPART_WORDS = [
    (r"\b(am peak|morning peak|morning rush|morning commute|am rush)\b", "am_peak"),
    (r"\b(pm peak|evening peak|evening rush|afternoon peak|evening commute|pm rush)\b", "pm_peak"),
    (r"\b(overnight|late night|late-night)\b", "overnight"),
    (r"\b(midday|mid-day|lunch)\b", "midday"),
    (r"\b(evening)\b", "evening"),
]
ZONE_ALIASES = {"jfk": "JFK Airport", "laguardia": "LaGuardia Airport", "lga": "LaGuardia Airport",
                "times square": "Times Sq/Theatre District", "newark": "Newark Airport"}
ORDINALS = {"first": 1, "top": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5}

REFUSALS = [
    (r"\b(driver'?s? name|passenger|rider'?s? name|phone number|license plate|plate number|home address|who was the driver|which driver|medallion)\b",
     "The data has no personal information about drivers or riders, so I can't answer that."),
    (r"\b(forecast|predict|projection|next (week|month|year)|will .* (be|get) (worse|better|longer))\b",
     "I report on what the trip records show. I don't forecast future waits from this chat; the model comparison is in the methodology notes."),
    (r"\b(delete|drop|update|insert|truncate|alter)\b.*\b(table|rows?|data|records?|warehouse)\b",
     "I have read-only access and can't change the data."),
    (r"\b(stock|bitcoin|poem|recipe|joke|football|election)\b",
     "That's outside what I can answer. I cover NYC for-hire pickup waits in the loaded TLC data."),
    (r"\b(driver pay|pay cut|bonus|commission|surge multiplier|algorithm change)\b",
     "The TLC records don't include driver pay or company settings, so I can't say whether that caused anything."),
]


@dataclass
class Plan:
    intent: str
    date: dt.date | None = None
    start: dt.date | None = None
    end: dt.date | None = None
    location_id: int | None = None
    zone_name: str | None = None
    unknown_zone: str | None = None
    daypart: str | None = None
    rank: int | None = None
    n: int = 5
    sql: str | None = None
    refusal: str | None = None
    notes: list[str] = field(default_factory=list)


@dataclass
class Draft:
    text: str
    refused: bool = False
    refusal_reason: str | None = None
    recommendations: list[dict] = field(default_factory=list)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _fmt(x, d=1):
    if x is None:
        return "n/a"
    out = f"{x:,.{d}f}"
    return out[1:] if out.startswith("-") and float(out.replace(",", "")) == 0 else out  # no "-0.0"


def _pct(x):
    return "n/a" if x is None else f"{x * 100:.0f}%"


def _dp(d):
    return f"{d.replace('_', ' ')} ({DAYPARTS[d]})" if d in DAYPARTS else str(d)


def parse(question: str, tb: Toolbox) -> Plan:
    q = question.strip()
    ql = q.lower()
    cov = tb.coverage()
    latest = cov["last_review_date"]

    if ql.startswith("sql:") or re.match(r"^\s*(with|select)\b", ql):
        return Plan("sql", sql=q[4:].strip() if ql.startswith("sql:") else q)
    for pattern, message in REFUSALS:
        if re.search(pattern, ql):
            return Plan("refuse", refusal=message)

    plan = Plan("unknown")
    iso = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", q)
    if len(iso) >= 2:
        plan.start, plan.end = sorted(dt.date.fromisoformat(x) for x in iso[:2])
    elif iso:
        plan.date = dt.date.fromisoformat(iso[0])
    m = re.search(r"\b(?:last|past)\s+(\d{1,3})\s+days?\b", ql)
    if m and latest:
        plan.end, plan.start = latest, latest - dt.timedelta(days=int(m.group(1)) - 1)
    elif re.search(r"\b(last|past) week\b", ql) and latest:
        plan.end, plan.start = latest, latest - dt.timedelta(days=6)
    if plan.date is None and re.search(r"\b(yesterday|latest|today|this morning|most recent)\b", ql):
        plan.date = latest

    for pattern, dp in DAYPART_WORDS:
        if re.search(pattern, ql):
            plan.daypart = dp
            break
    for dp in DAYPARTS:
        # Only the column-style names (am_peak, pm_peak); plain words are handled above, and a bare
        # "evening" check here used to override "evening rush" (engineering log #11).
        if "_" in dp and dp in ql:
            plan.daypart = dp

    m = re.search(r"(?:#|number |no\. ?|rank )(\d{1,2})\b", ql)
    if m:
        plan.rank = int(m.group(1))
    else:
        for word, r in ORDINALS.items():
            if re.search(rf"\b{word} (problem|item|priority|one|zone)\b", ql):
                plan.rank = r
    m = re.search(r"\btop (\d{1,2})\b", ql)
    if m:
        plan.n = max(1, min(20, int(m.group(1))))

    nq = f" {_norm(q)} "
    best = None
    for z in tb.zones():
        zn = _norm(z["zone_name"])
        if len(zn) >= 3 and f" {zn} " in nq and (best is None or len(zn) > len(_norm(best["zone_name"]))):
            best = z
    if best is None:
        for alias, name in ZONE_ALIASES.items():
            if re.search(rf"\b{alias}\b", ql):
                best = next((z for z in tb.zones() if z["zone_name"] == name), None)
                break
    if best is None:
        m = re.search(r"\b(?:in|at|for|around|near)\s+([A-Z][\w'/.-]*(?:\s+[A-Z][\w'/.-]*)*)", q)
        if m and m.group(1).lower() not in {"nyc", "new york", "new york city", "the"} and not re.match(r"\d", m.group(1)):
            hit = tb.find_zone(m.group(1))
            if hit.rows and hit.rows[0]["match_score"] >= 1.0:
                best = hit.rows[0]
            else:
                plan.unknown_zone = m.group(1)
    if best:
        plan.location_id, plan.zone_name = int(best["location_id"]), best["zone_name"]

    if re.search(r"\b(coverage|date range|which dates|what dates|how many days|how far back|what data)\b", ql):
        plan.intent = "coverage"
    elif re.search(r"\b(why|explain|cause|caused|what happened|what went wrong|driver behind|root cause)\b", ql):
        plan.intent = "explain"
    elif re.search(r"\b(trend|over time|history|last \d+ days|past \d+ days|last week|past week|daily)\b", ql) and (plan.location_id or plan.unknown_zone):
        plan.intent = "trend"
    elif re.search(r"\b(city ?wide|overall|across (the city|nyc|new york)|whole city|all of nyc|system ?wide)\b", ql):
        plan.intent = "city"
    elif re.search(r"\b(top|priorit|investigate|8 ?am|briefing|worst|flagged|problems?|list)\b", ql):
        plan.intent = "priorities"
    elif plan.location_id or plan.unknown_zone:
        plan.intent = "explain" if plan.daypart else "trend"
    return plan


def answer(question: str, tb: Toolbox) -> Draft:
    plan = parse(question, tb)
    try:
        return _answer(plan, tb)
    except ToolError as e:
        return Draft(f"I couldn't answer that: {e}.", refused=True, refusal_reason=str(e))


def _answer(plan: Plan, tb: Toolbox) -> Draft:
    if plan.intent == "refuse":
        reason = plan.refusal or "I can't answer that."
        return Draft(reason, refused=True, refusal_reason=reason)
    if plan.unknown_zone and not plan.location_id:
        hits = tb.find_zone(plan.unknown_zone)
        tail = (" Closest names: " + ", ".join(r["zone_name"] for r in hits.rows[:3]) + ".") if hits.rows else ""
        return Draft(f"I can't find a taxi zone called \"{plan.unknown_zone}\" in the TLC zone list.{tail}",
                     refused=True, refusal_reason="unknown zone")
    if plan.intent == "sql":
        if not plan.sql:
            raise ToolError("no SQL to run")
        r = tb.run_sql(plan.sql)
        if not r.rows:
            return Draft("The query ran and returned no rows.")
        cols = list(r.rows[0])
        lines = [" | ".join(cols)] + [" | ".join(_cell(row[c]) for c in cols) for row in r.rows[:20]]
        more = f"\n(first 20 of {len(r.rows)} rows)" if len(r.rows) > 20 else ""
        return Draft("Query result:\n" + "\n".join(lines) + more)
    if plan.intent == "coverage":
        c = tb.data_coverage().rows[0]
        return Draft(f"The data covers {c['first_date']} to {c['last_date']} ({c['n_days']:,} days) across "
                     f"{c['n_zones']:,} taxi zones. The latest service date with a priority list is {c['last_review_date']}.")
    if plan.intent == "priorities":
        return _priorities(plan, tb)
    if plan.intent == "explain":
        return _explain(plan, tb)
    if plan.intent == "trend":
        return _trend(plan, tb)
    if plan.intent == "city":
        return _city(plan, tb)
    return Draft("I can answer questions about the daily pickup-delay priority list, why a zone was flagged, "
                 "a zone's wait trend and citywide waits. Try \"What should we investigate first this morning?\"",
                 refused=True, refusal_reason="unclear question")


def _cell(v):
    if isinstance(v, float):
        return f"{v:,.3f}"
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()[:10]
    return str(v)


def _problem_line(i, r):
    return (f"{i}. {r['zone_name']} ({r['borough']}), {_dp(r['daypart'])}: waits averaged {_fmt(r['wait_mean_min'])} min "
            f"against a {_fmt(r['base_wait_mean_min'])} min baseline, a change of {_fmt(r['excess_wait_min'])} min. "
            f"Holding the demand mix fixed, slower service accounts for {_fmt(r['performance_effect_min'])} min "
            f"(z = {_fmt(r['performance_z'])}) and the mix for {_fmt(r['mix_effect_min'])} min, about "
            f"{_fmt(r['excess_rider_minutes'], 0)} extra rider-minutes. "
            f"Likely driver: {DRIVER_LABELS[r['primary_driver']]}. Action: {ACTIONS[r['primary_driver']]}")


def _priorities(plan: Plan, tb: Toolbox) -> Draft:
    r = tb.top_priorities(plan.date.isoformat() if plan.date else None, max(plan.n, plan.rank or 0))
    d = r.args["review_date"]
    if not r.rows:
        return Draft(f"Nothing was flagged on {d}: no zone-daypart had a performance-driven wait increase "
                     f"strong enough to pass the thresholds.")
    rows = r.rows if plan.rank is None else [x for x in r.rows if x["priority_rank"] == plan.rank]
    if plan.rank and not rows:
        return Draft(f"Only {r.meta['n_flagged']} problems were flagged on {d}, so there is no number {plan.rank}.",
                     refused=True, refusal_reason="rank out of range")
    nf = r.meta["n_flagged"]
    head = (f"For service date {d}, {nf} zone-daypart{'s were' if nf != 1 else ' was'} flagged. "
            + ("The ones to investigate first:" if plan.rank is None else "Number {}:".format(plan.rank)))
    lines = [_problem_line(x["priority_rank"], x) for x in rows]
    recs = [{"review_date": str(x["review_for_date"]), "location_id": x["location_id"], "daypart": x["daypart"],
             "driver": x["primary_driver"]} for x in rows]
    return Draft(head + "\n" + "\n".join(lines), recommendations=recs)


def _explain(plan: Plan, tb: Toolbox) -> Draft:
    if plan.location_id is None and plan.rank:
        top = tb.top_priorities(plan.date.isoformat() if plan.date else None, plan.rank)
        hit = [x for x in top.rows if x["priority_rank"] == plan.rank]
        if not hit:
            return Draft(f"There is no number {plan.rank} on the list for {top.args['review_date']}.", refused=True,
                         refusal_reason="rank out of range")
        plan.location_id, plan.daypart, plan.date = hit[0]["location_id"], hit[0]["daypart"], hit[0]["review_for_date"]
    if plan.location_id is None:
        return Draft("Which zone do you mean? Name a zone or a rank on the list, for example \"Why is number 1 on the list?\"",
                     refused=True, refusal_reason="no zone given")
    d = plan.date or tb.coverage()["last_review_date"]
    if plan.daypart is None:
        flagged = tb.run_sql(
            "select daypart, performance_effect_min from reporting.rpt_zone_daypart_problems "
            f"where location_id = {int(plan.location_id)} and request_date = date '{d}' "
            "order by is_flagged desc, performance_effect_min desc nulls last limit 1")
        if not flagged.rows:
            return Draft(f"{plan.zone_name} had no trips on {d}.")
        plan.daypart = flagged.rows[0]["daypart"]
    r = tb.explain_problem(str(d), plan.location_id, plan.daypart)
    if not r.rows:
        return Draft(r.note[0].upper() + r.note[1:] + ".")
    x = r.rows[0]
    hist = r.meta["history"]
    n_flag = sum(1 for h in hist if h["is_flagged"])
    parts = [f"{x['zone_name']} ({x['borough']}), {_dp(x['daypart'])} on {x['review_for_date']}: waits averaged "
             f"{_fmt(x['wait_mean_min'])} min (median {_fmt(x['wait_p50_min'])}, 90th percentile {_fmt(x['wait_p90_min'])}) "
             f"against a same-weekday baseline of {_fmt(x['base_wait_mean_min'])} min over {x['base_n_days']} weeks."]
    if x["excess_wait_min"] is None:
        parts.append("There isn't enough baseline history to split the change into mix and performance.")
    else:
        parts.append(f"Of the {_fmt(x['excess_wait_min'])} min change, {_fmt(x['mix_effect_min'])} min comes from the mix of "
                     f"hours, companies and wheelchair requests, and {_fmt(x['performance_effect_min'])} min from slower "
                     f"service for the same mix (z = {_fmt(x['performance_z'])}).")
    if x["is_flagged"]:
        parts.append(f"It ranked {x['priority_rank']} on the list (score {_fmt(x['priority_score'], 2)}) and was flagged "
                     f"on {n_flag} of the {len(hist)} days up to and including this one.")
    else:
        parts.append("It was not flagged: the performance change was below the flag thresholds.")
    evidence = []
    if x["dispatch_delta_min"] is not None and x["on_scene_coverage"]:
        evidence.append(f"time from request to driver arrival changed by {_fmt(x['dispatch_delta_min'])} min and "
                        f"arrival to pickup by {_fmt(x['boarding_delta_min'])} min (on-scene times recorded for "
                        f"{_pct(x['on_scene_coverage'])} of trips)")
    if x["supply_ratio_change_pct"] is not None:
        evidence.append(f"nearby dropoffs per request changed by {_pct(x['supply_ratio_change_pct'])}")
    if x["demand_change_pct"] is not None:
        evidence.append(f"requests changed by {_pct(x['demand_change_pct'])} against the baseline")
    if x["precip_mm"]:
        evidence.append(f"{_fmt(x['precip_mm'])} mm of rain fell during the daypart ({x['n_wet_hours']} wet hours)")
    if evidence:
        parts.append("Supporting signals: " + "; ".join(evidence) + ".")
    recs = []
    if x["is_flagged"] and x["primary_driver"]:
        parts.append(f"Likely driver: {DRIVER_LABELS[x['primary_driver']]}. Action: {ACTIONS[x['primary_driver']]}")
        recs.append({"review_date": str(x["review_for_date"]), "location_id": x["location_id"], "daypart": x["daypart"],
                     "driver": x["primary_driver"]})
    return Draft(" ".join(parts), recommendations=recs)


def _trend(plan: Plan, tb: Toolbox) -> Draft:
    if plan.location_id is None:
        return Draft("Which zone do you mean?", refused=True, refusal_reason="no zone given")
    end = plan.end or plan.date or tb.coverage()["last_review_date"]
    start = plan.start or end - dt.timedelta(days=13)
    r = tb.zone_trend(plan.location_id, str(start), str(end), plan.daypart)
    if not r.rows:
        return Draft(f"{plan.zone_name} had no trips between {start} and {end}.")
    s = r.meta["summary"][0]
    flagged = [x for x in r.rows if x["is_flagged"]]
    worst = max((x for x in r.rows if x["performance_effect_min"] is not None),
                key=lambda x: x["performance_effect_min"], default=None)
    scope = _dp(plan.daypart) if plan.daypart else "all dayparts"
    text = (f"{plan.zone_name}, {scope}, {r.args['start_date']} to {r.args['end_date']}: waits averaged "
            f"{_fmt(s['wait_mean_min'])} min over {_fmt(s['n_valid_wait'], 0)} trips, and {s['n_flagged_days']} "
            f"zone-daypart-days were flagged.")
    if worst:
        text += (f" The largest performance-driven increase was {_fmt(worst['performance_effect_min'])} min on "
                 f"{worst['request_date']} ({_dp(worst['daypart'])}).")
    if flagged:
        text += " Flagged: " + ", ".join(f"{x['request_date']} {x['daypart']}" for x in flagged[:10]) + "."
    return Draft(text)


def _city(plan: Plan, tb: Toolbox) -> Draft:
    end = plan.end or plan.date or tb.coverage()["last_review_date"]
    start = plan.start or plan.date or end - dt.timedelta(days=6)
    r = tb.city_summary(str(start), str(end))
    if not r.rows or not r.rows[0]["n_requests"]:
        return Draft(f"There are no trips between {start} and {end} in the data.")
    allrow = next(x for x in r.rows if x["daypart"] == "all")
    by = [x for x in r.rows if x["daypart"] != "all"]
    worst = max(by, key=lambda x: x["wait_mean_min"] or 0)
    return Draft(f"Citywide from {start} to {end}: {_fmt(allrow['n_requests'], 0)} requests, mean wait "
                 f"{_fmt(allrow['wait_mean_min'])} min, {_pct(allrow['long_wait_share'])} of trips waited past the "
                 f"long-wait threshold, and {_fmt(allrow['n_flagged_cells'], 0)} zone-daypart problems were flagged. "
                 f"The slowest daypart was {_dp(worst['daypart'])} at {_fmt(worst['wait_mean_min'])} min.")

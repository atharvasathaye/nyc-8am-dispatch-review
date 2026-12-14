"""The agent's tools: fixed, parameterised queries over the reporting layer, plus validated SQL.

Every call returns a ToolResult with an evidence id. Answers may only state numbers, dates,
zones and actions that appear in the evidence (see verify.py).
"""
from __future__ import annotations

import datetime as dt
import difflib
import re
from dataclasses import dataclass, field
from typing import Any

import duckdb

from . import sqlguard

DAYPARTS = {
    "overnight": "12 AM to 6 AM", "am_peak": "6 AM to 10 AM", "midday": "10 AM to 4 PM",
    "pm_peak": "4 PM to 8 PM", "evening": "8 PM to 12 AM",
}

# One playbook action per driver. The dbt model writes the same text; keeping it here lets
# the verifier check that a recommendation matches the driver the data assigned.
ACTIONS = {
    "driver_supply_shortfall": "Check driver positioning for this zone and daypart; nearby zones with surplus dropoffs are the first place to pull supply from.",
    "pickup_friction": "Pull a sample of trips with long arrival-to-pickup gaps and check pickup-point placement, curb access and rider notifications.",
    "demand_surge": "Look for an event or transit disruption behind the extra requests; if it recurs, add it to the event calendar and pre-position supply.",
    "weather": "Review whether the wet-weather playbook started early enough for this zone and daypart.",
    "slow_dispatch": "Drivers took longer to arrive without a clear drop in local supply; check dispatch radius and matching settings for this area.",
    "unexplained": "No single driver explains the delay; review trip-level records before acting.",
}
DRIVER_LABELS = {
    "driver_supply_shortfall": "driver supply shortfall", "pickup_friction": "pickup friction",
    "demand_surge": "demand surge", "weather": "weather", "slow_dispatch": "slow dispatch",
    "unexplained": "no single explained driver",
}


class ToolError(ValueError):
    """Bad arguments or nothing to return; the message is shown to the model or user."""


@dataclass
class ToolResult:
    evidence_id: str
    tool: str
    args: dict
    rows: list[dict]
    note: str = ""
    meta: dict = field(default_factory=dict)

    def as_payload(self) -> dict:
        return {"evidence_id": self.evidence_id, "tool": self.tool, "note": self.note,
                "rows": [_jsonable(r) for r in self.rows]}


def _jsonable(row: dict) -> dict:
    out: dict[str, Any] = {}
    for k, v in row.items():
        if isinstance(v, (dt.date, dt.datetime)):
            out[k] = v.isoformat()[:10]
        elif isinstance(v, float):
            out[k] = round(v, 4)
        else:
            out[k] = v
    return out


def _date(value: Any, name: str = "date") -> dt.date:
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except ValueError:
        raise ToolError(f"{name} must be a date like 2025-03-14, got {value!r}") from None


TOOL_SPECS = [
    {"name": "data_coverage", "description": "Date range, number of zones and latest review date available in the warehouse. Call first when unsure which dates exist.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "find_zone", "description": "Look up NYC taxi zones by name (fuzzy). Returns location_id, zone_name, borough.",
     "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"], "additionalProperties": False}},
    {"name": "top_priorities", "description": "The ranked pickup-delay problems for one service date (the 8 AM list for the next morning). Omit review_date for the latest date.",
     "input_schema": {"type": "object", "properties": {"review_date": {"type": "string", "description": "YYYY-MM-DD service date"},
                                                        "n": {"type": "integer", "minimum": 1, "maximum": 20}},
                      "additionalProperties": False}},
    {"name": "explain_problem", "description": "Full evidence for one zone and daypart on one date: waits vs baseline, mix vs performance split, z-score, drivers, weather, recent flag history and the playbook action.",
     "input_schema": {"type": "object", "properties": {"review_date": {"type": "string"}, "location_id": {"type": "integer"},
                                                        "daypart": {"type": "string", "enum": list(DAYPARTS)}},
                      "required": ["review_date", "location_id", "daypart"], "additionalProperties": False}},
    {"name": "zone_trend", "description": "Daily wait history for one zone (optionally one daypart) between two dates, with baseline and flags.",
     "input_schema": {"type": "object", "properties": {"location_id": {"type": "integer"}, "daypart": {"type": "string", "enum": list(DAYPARTS)},
                                                        "start_date": {"type": "string"}, "end_date": {"type": "string"}},
                      "required": ["location_id", "start_date", "end_date"], "additionalProperties": False}},
    {"name": "city_summary", "description": "Citywide requests, mean wait, long-wait share and flagged problems between two dates, by daypart and overall.",
     "input_schema": {"type": "object", "properties": {"start_date": {"type": "string"}, "end_date": {"type": "string"}},
                      "required": ["start_date", "end_date"], "additionalProperties": False}},
    {"name": "run_sql", "description": "Read-only DuckDB SELECT over allow-listed tables: " + ", ".join(sorted(sqlguard.ALLOWED_TABLES))
        + ". Use schema-qualified names. Results are capped at 200 rows. Prefer the other tools when they fit.",
     "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"], "additionalProperties": False}},
]


class Toolbox:
    def __init__(self, con: duckdb.DuckDBPyConnection):
        self.con = con
        self.calls: list[ToolResult] = []
        self._zones: list[dict] | None = None

    # ---- helpers -------------------------------------------------------------------------
    def _q(self, sql: str, params: list | None = None) -> list[dict]:
        cur = self.con.execute(sql, params or [])
        cols = [d[0] for d in cur.description or []]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

    def _record(self, tool: str, args: dict, rows: list[dict], note: str = "", **meta) -> ToolResult:
        r = ToolResult(f"E{len(self.calls) + 1}", tool, args, rows, note, meta)
        self.calls.append(r)
        return r

    def zones(self) -> list[dict]:
        if self._zones is None:
            self._zones = self._q("select location_id, zone_name, borough, is_airport from marts.dim_zone "
                                  "where not is_unknown order by location_id")
        return self._zones

    def zone(self, location_id: int) -> dict:
        for z in self.zones():
            if z["location_id"] == int(location_id):
                return z
        raise ToolError(f"there is no taxi zone with location_id {location_id}")

    def _check_daypart(self, daypart):
        if daypart is not None and daypart not in DAYPARTS:
            raise ToolError(f"daypart must be one of {', '.join(DAYPARTS)}")

    def coverage(self) -> dict:
        return self._q("""
            select min(request_date) as first_date, max(request_date) as last_date,
                   count(distinct request_date) as n_days,
                   (select count(*) from marts.dim_zone where not is_unknown) as n_zones,
                   (select max(request_date) from reporting.rpt_zone_daypart_problems) as last_review_date
            from reporting.rpt_city_daily""")[0]

    def _in_coverage(self, d: dt.date):
        c = self.coverage()
        if c["first_date"] is None or not (c["first_date"] <= d <= c["last_date"]):
            self._record("data_coverage", {}, [c])  # the refusal quotes these dates, so they are evidence
            raise ToolError(f"{d} is outside the data, which covers {c['first_date']} to {c['last_date']}")

    # ---- tools ---------------------------------------------------------------------------
    def data_coverage(self) -> ToolResult:
        return self._record("data_coverage", {}, [self.coverage()])

    def find_zone(self, name: str) -> ToolResult:
        key = re.sub(r"[^a-z0-9 ]", " ", str(name).lower()).strip()
        if not key:
            raise ToolError("give a zone name to look up")
        scored = []
        for z in self.zones():
            zn = re.sub(r"[^a-z0-9 ]", " ", z["zone_name"].lower())
            score = difflib.SequenceMatcher(None, key, zn).ratio()
            if key in zn or zn in key:
                score += 1.0
            scored.append((score, z))
        scored.sort(key=lambda t: -t[0])
        rows = [dict(z, match_score=round(s, 3)) for s, z in scored[:5] if s >= 0.6]
        note = "" if rows else f"no zone name is close to '{name}'"
        return self._record("find_zone", {"name": name}, rows, note)

    def top_priorities(self, review_date: str | None = None, n: int = 5) -> ToolResult:
        n = int(n)
        if not 1 <= n <= 20:
            raise ToolError("n must be between 1 and 20")
        d = _date(review_date, "review_date") if review_date else self.coverage()["last_review_date"]
        if d is None:
            raise ToolError("no review dates are available yet")
        self._in_coverage(d)
        rows = self._q("""
            select review_for_date, briefing_date, priority_rank, location_id, zone_name, borough, daypart,
                   priority_score, severity_score, volume_score, persistence_score, confidence_score,
                   primary_driver, recommended_action, n_valid_wait, wait_mean_min, base_wait_mean_min,
                   excess_wait_min, mix_effect_min, performance_effect_min, performance_z,
                   excess_rider_minutes, flagged_days_in_window, long_wait_share, base_long_wait_share
            from reporting.rpt_daily_priorities where review_for_date = ? and priority_rank <= ?
            order by priority_rank""", [d, n])
        total = self._q("select count(*) as n from reporting.rpt_daily_priorities where review_for_date = ?", [d])[0]["n"]
        note = f"{total} zone-dayparts were flagged on {d}" if rows else f"no zone-daypart was flagged on {d}"
        return self._record("top_priorities", {"review_date": str(d), "n": n}, rows, note, n_flagged=total)

    def explain_problem(self, review_date: str, location_id: int, daypart: str) -> ToolResult:
        d = _date(review_date, "review_date")
        self._check_daypart(daypart)
        z = self.zone(location_id)
        self._in_coverage(d)
        rows = self._q("""
            select p.request_date as review_for_date, p.location_id, p.zone_name, p.borough, p.daypart,
                   p.day_type, p.is_holiday, p.n_requests, p.n_valid_wait, p.wait_mean_min, p.wait_p50_min,
                   p.wait_p90_min, p.long_wait_share, p.base_wait_mean_min, p.base_long_wait_share,
                   p.base_requests_per_day, p.base_n_days, p.expected_mix_wait_min, p.excess_wait_min,
                   p.mix_effect_min, p.performance_effect_min, p.effect_se_min, p.performance_z,
                   p.excess_rider_minutes, p.demand_change_pct, p.dispatch_mean_min, p.base_dispatch_mean_min,
                   p.dispatch_delta_min, p.boarding_mean_min, p.base_boarding_mean_min, p.boarding_delta_min,
                   p.on_scene_coverage, p.supply_ratio, p.base_supply_ratio, p.supply_ratio_change_pct,
                   p.precip_mm, p.n_wet_hours, p.snowfall_cm, p.avg_temp_c, p.is_flagged,
                   r.priority_rank, r.priority_score, r.severity_score, r.volume_score, r.persistence_score,
                   r.confidence_score, r.primary_driver, r.recommended_action, r.flagged_days_in_window
            from reporting.rpt_zone_daypart_problems p
            left join reporting.rpt_daily_priorities r
              on r.review_for_date = p.request_date and r.location_id = p.location_id and r.daypart = p.daypart
            where p.request_date = ? and p.location_id = ? and p.daypart = ?""", [d, int(location_id), daypart])
        history = self._q("""
            select request_date, wait_mean_min, base_wait_mean_min, performance_effect_min, is_flagged
            from reporting.rpt_zone_daypart_problems
            where location_id = ? and daypart = ? and request_date between ? - interval 6 day and ?
            order by request_date""", [int(location_id), daypart, d, d])
        note = "" if rows else f"{z['zone_name']} had no trips in the {daypart} daypart on {d}"
        return self._record("explain_problem", {"review_date": str(d), "location_id": int(location_id), "daypart": daypart},
                            rows, note, history=history)

    def zone_trend(self, location_id: int, start_date: str, end_date: str, daypart: str | None = None) -> ToolResult:
        a, b = _date(start_date, "start_date"), _date(end_date, "end_date")
        if b < a:
            raise ToolError("end_date is before start_date")
        if (b - a).days > 120:
            raise ToolError("ask for at most 120 days at a time")
        self._check_daypart(daypart)
        z = self.zone(location_id)
        sql = """
            select request_date, daypart, n_requests, wait_mean_min, base_wait_mean_min, long_wait_share,
                   performance_effect_min, mix_effect_min, is_flagged
            from reporting.rpt_zone_daypart_problems
            where location_id = ? and request_date between ? and ?"""
        params = [int(location_id), a, b]
        if daypart:
            sql += " and daypart = ?"
            params.append(daypart)
        rows = self._q(sql + " order by request_date, daypart", params)
        summary = self._q("""
            select sum(n_valid_wait) as n_valid_wait,
                   sum(wait_mean_min * n_valid_wait) / nullif(sum(n_valid_wait), 0) as wait_mean_min,
                   sum(case when is_flagged then 1 else 0 end) as n_flagged_days
            from reporting.rpt_zone_daypart_problems
            where location_id = ? and request_date between ? and ?""" + (" and daypart = ?" if daypart else ""), params)
        note = "" if rows else f"no trips for {z['zone_name']} in that range"
        return self._record("zone_trend", {"location_id": int(location_id), "daypart": daypart,
                                           "start_date": str(a), "end_date": str(b)}, rows, note, summary=summary,
                            zone=z)

    def city_summary(self, start_date: str, end_date: str) -> ToolResult:
        a, b = _date(start_date, "start_date"), _date(end_date, "end_date")
        if b < a:
            raise ToolError("end_date is before start_date")
        rows = self._q("""
            with c as (select * from reporting.rpt_city_daily where request_date between ? and ?)
            select daypart, sum(n_requests) as n_requests,
                   sum(wait_mean_min * n_valid_wait) / nullif(sum(n_valid_wait), 0) as wait_mean_min,
                   sum(long_wait_share * n_valid_wait) / nullif(sum(n_valid_wait), 0) as long_wait_share,
                   sum(n_flagged_cells) as n_flagged_cells
            from c group by grouping sets ((daypart), ())
            order by daypart nulls first""", [a, b])
        for r in rows:
            r["daypart"] = r["daypart"] or "all"
        note = "" if rows and rows[0]["n_requests"] else f"no trips between {a} and {b}"
        return self._record("city_summary", {"start_date": str(a), "end_date": str(b)}, rows, note)

    def run_sql(self, query: str) -> ToolResult:
        try:
            v, rows = sqlguard.run(self.con, query)
        except sqlguard.SqlRejected as e:
            raise ToolError(f"SQL rejected: {e}") from None
        return self._record("run_sql", {"query": query}, rows, f"tables: {', '.join(v.tables)}", executed=v.executed)

    # ---- dispatch ------------------------------------------------------------------------
    def call(self, name: str, args: dict) -> ToolResult:
        spec = next((s for s in TOOL_SPECS if s["name"] == name), None)
        if spec is None:
            raise ToolError(f"unknown tool {name}")
        schema: dict[str, Any] = spec["input_schema"]  # type: ignore[assignment]
        props = schema["properties"]
        extra = set(args) - set(props)
        if extra:
            raise ToolError(f"unexpected arguments: {', '.join(sorted(extra))}")
        missing = [k for k in schema.get("required", []) if args.get(k) is None]
        if missing:
            raise ToolError(f"missing arguments: {', '.join(missing)}")
        for k, v in args.items():
            if v is not None and props[k].get("type") == "integer":
                if isinstance(v, bool) or not isinstance(v, (int, float, str)) or not re.fullmatch(r"-?\d+", str(v).split(".")[0]):
                    raise ToolError(f"{k} must be an integer")
                args[k] = int(float(v))
        return getattr(self, name)(**args)

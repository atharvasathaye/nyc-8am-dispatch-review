"""Write the 8 AM briefing for one service date, with every figure checked against query results.

    python -m dispatch_review.briefing                     # latest service date in the warehouse
    python -m dispatch_review.briefing --date 2026-03-17 --out reports/briefings

TLC publishes trip records about two months after the month ends, so a briefing is a replay of
the morning after `--date`, built exactly as it would have been that morning (the baselines only
look backwards). The briefing is written as Markdown plus a JSON sidecar with the evidence log.
If the verifier finds any figure that no query returned, the briefing is not written and the
command exits with status 2.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from . import config as cfg
from .agent import sqlguard
from .agent.planner import _dp, _fmt, _pct, _problem_line
from .agent.tools import Toolbox
from .agent.verify import verify

TOP_N = 5
REPEAT_DAYS = 7
REPEAT_MIN = 3


def build(date: str | None = None, warehouse: str | None = None) -> dict:
    path = str(warehouse or cfg.WAREHOUSE_PATH)
    tb = Toolbox(sqlguard.agent_connection(path))
    cov = tb.data_coverage().rows[0]
    d = dt.date.fromisoformat(date) if date else cov["last_review_date"]
    top = tb.top_priorities(d.isoformat(), TOP_N)
    city = tb.city_summary(d.isoformat(), d.isoformat())
    allrow = next((r for r in city.rows if r["daypart"] == "all"), None)
    base = tb.run_sql(f"""
        with b as (
            select sum(wait_mean_min * n_valid_wait) / nullif(sum(n_valid_wait), 0) as base_wait_mean_min
            from reporting.rpt_city_daily
            where request_date in (date '{d}' - 7, date '{d}' - 14, date '{d}' - 21, date '{d}' - 28)),
        c as (
            select sum(wait_mean_min * n_valid_wait) / nullif(sum(n_valid_wait), 0) as wait_mean_min
            from reporting.rpt_city_daily where request_date = date '{d}')
        select b.base_wait_mean_min, round(c.wait_mean_min, 1) - round(b.base_wait_mean_min, 1) as change_min
        from b, c""").rows[0]
    repeat = tb.run_sql(f"""
        select zone_name, daypart, count(*) as flagged_days
        from reporting.rpt_zone_daypart_problems
        where is_flagged and request_date between date '{d}' - {REPEAT_DAYS - 1} and date '{d}'
        group by zone_name, daypart having count(*) >= {REPEAT_MIN}
        order by flagged_days desc, zone_name limit 10""").rows

    # Data checks read an intermediate table the agent may not query through run_sql, so they are
    # pulled here and recorded in the same evidence log the verifier checks against.
    cur = tb.con.execute("""
        select sum(n_rows) as n_rows, sum(n_duplicate) as n_duplicate, sum(n_rows - n_valid_wait) as n_excluded,
               sum(n_unknown_zone) as n_unknown_zone,
               100.0 * sum(n_rows - n_valid_wait) / nullif(sum(n_rows), 0) as excluded_pct
        from intermediate.int_dq__monthly where source_month = strftime(?::date, '%Y-%m')""", [d])
    dq = dict(zip([c[0] for c in cur.description or []], cur.fetchone() or ()))
    tb._record("data_quality", {"month": d.strftime("%Y-%m")}, [dq])

    lines = [f"# 8 AM Dispatch Review: {d.strftime('%A')} {d.isoformat()}", "",
             f"Briefing for the morning of {(d + dt.timedelta(days=1)).isoformat()}, built only from trips requested "
             f"on or before {d.isoformat()}.", ""]
    if allrow and allrow["n_requests"]:
        delta = base["change_min"]
        lines.append(f"**Citywide:** {_fmt(allrow['n_requests'], 0)} requests and a mean wait of "
                     f"{_fmt(allrow['wait_mean_min'])} min"
                     + (f" against {_fmt(base['base_wait_mean_min'])} min on the same weekday over the previous four "
                        f"weeks ({'no change' if round(delta, 1) == 0 else ('+' if delta > 0 else '') + _fmt(delta) + ' min'})"
                        if delta is not None else "")
                     + f". {_pct(allrow['long_wait_share'])} of riders waited 10 minutes or more.")
    lines.append("")
    n = top.meta["n_flagged"]
    if top.rows:
        lines += [f"## Investigate first ({n} zone-daypart{'s' if n != 1 else ''} flagged)", ""]
        for r in top.rows:
            lines.append(_problem_line(r["priority_rank"], r)
                         + f" Flagged on {r['flagged_days_in_window']} of the last {REPEAT_DAYS} days.")
        if n > len(top.rows):
            more = n - len(top.rows)
            # derived from two logged values; recorded so the evidence check can see it
            tb._record("derived", {"n_flagged": n, "n_listed": len(top.rows)}, [{"n_more_flagged": more}])
            lines.append(f"\n{more} more flagged problems are in the dashboard's priority table.")
    else:
        lines += ["## Investigate first", "", "Nothing passed the flag thresholds for this date."]
    lines.append("")
    if repeat:
        lines += [f"## Repeat problems (flagged on {REPEAT_MIN} or more of the last {REPEAT_DAYS} days)", ""]
        lines += [f"- {r['zone_name']}, {_dp(r['daypart'])}: {r['flagged_days']} days" for r in repeat]
        lines.append("")
    if dq["n_rows"]:
        lines += ["## Data checks for the month", "",
                  f"- {_fmt(dq['n_rows'], 0)} trip records loaded; {_fmt(dq['n_duplicate'], 0)} exact duplicates removed.",
                  f"- {_fmt(dq['n_excluded'], 0)} trips left out of wait figures (invalid or missing timestamps, "
                  f"negative or implausible waits), {_fmt(dq['excluded_pct'], 2)}% of records.",
                  f"- {_fmt(dq['n_unknown_zone'], 0)} trips had an unknown pickup zone.", ""]
    body = "\n".join(lines).rstrip() + "\n"
    recs = [{"review_date": str(r["review_for_date"]), "location_id": r["location_id"], "daypart": r["daypart"],
             "driver": r["primary_driver"]} for r in top.rows]
    v = verify(body, tb.calls, "", [z["zone_name"] for z in tb.zones()], recs)
    footer = (f"\n---\nEvery figure above was matched to one of {len(tb.calls)} logged query results "
              f"({v.n_numbers_checked} numbers checked). Problem definitions and thresholds: docs/methodology.md.\n")
    return {"date": d.isoformat(), "markdown": body + footer, "verified": v.ok, "problems": v.problems(),
            "recommendations": recs, "evidence": [e.as_payload() | {"tool": e.tool} for e in tb.calls]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", help="service date (YYYY-MM-DD); default: latest in the warehouse")
    ap.add_argument("--out", default=None, help="folder to write briefing_<date>.md and .json into")
    a = ap.parse_args(argv)
    b = build(a.date)
    if not b["verified"]:
        print("Briefing not written: " + "; ".join(b["problems"]), file=sys.stderr)
        sys.exit(2)
    if a.out:
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / f"briefing_{b['date']}.md").write_text(b["markdown"])
        (out / f"briefing_{b['date']}.json").write_text(json.dumps(b, indent=2, default=str))
        print(f"wrote {out / ('briefing_' + b['date'] + '.md')}")
    else:
        print(b["markdown"])


if __name__ == "__main__":
    main()

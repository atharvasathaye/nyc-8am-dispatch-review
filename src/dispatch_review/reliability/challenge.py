""""Challenge this alert": hold the ride mix constant and see whether a raw rise survives.

Predeclared search (fixed before looking at results; docs/metric_contract.md):
  * Alerts searched = every eligible zone-week whose raw late share rose by at least
    ALERT_MIN_RISE_PP against its 8-week baseline (what a raw-jump rule would flag).
  * Reversal     = the within-cell (mix-held) change is zero or negative.
  * Attenuation  = the within-cell change is positive but less than half of the raw rise.
  * Strongest    = the reversal with the largest raw rise (ties: more rides).
The count of alerts searched is reported with the example, and the example is labelled
exploratory: picking the most striking case out of many is a search, not a test.

The same is done for the city, day by day, against the 8 preceding same weekdays.

`verdict` turns one decomposition into an action: investigate, hold, or watch."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import contract as C
from .decompose import decompose, decompose_groups

ALERT_MIN_RISE_PP = 2.0
HOLD_MIX_SHARE = 0.5          # attenuation: mix-held change below half of the raw change


def classify(raw_pp: float, within_pp: float) -> str:
    if raw_pp < ALERT_MIN_RISE_PP:
        return "no alert"
    if within_pp <= 0:
        return "reversal"
    if within_pp < HOLD_MIX_SHARE * raw_pp:
        return "attenuation"
    return "survives"


def search_zone_weeks(cand: pd.DataFrame) -> dict:
    c = cand[cand["eligible"]].copy()
    c["raw_pp"] = 100 * c["raw_change"]
    c["within_pp"] = 100 * c["within"]
    c["mix_pp"] = 100 * c["mix"]
    c["class"] = [classify(r, w) for r, w in zip(c["raw_pp"], c["within_pp"])]
    alerts = c[c["class"] != "no alert"]
    rev = alerts[alerts["class"] == "reversal"].sort_values(["raw_pp", "n1"], ascending=False)
    att = alerts[alerts["class"] == "attenuation"].sort_values(["raw_pp", "n1"], ascending=False)
    return {
        "eligible_zone_weeks": int(len(c)),
        "alerts_searched": int(len(alerts)),
        "counts": alerts["class"].value_counts().to_dict(),
        "strongest_reversal": rev.head(1).to_dict("records"),
        "strongest_attenuation": att.head(1).to_dict("records"),
        "top_reversals": rev.head(10).to_dict("records"),
    }


def city_days(day_cells: pd.DataFrame, n_days: int = C.DAILY_BASELINE_DAYS) -> pd.DataFrame:
    """Each day vs the 8 preceding same weekdays, city-wide, cells = zone x band x provider."""
    d = day_cells.copy()
    days = sorted(d["period"].unique())
    out = []
    for day in days:
        prior = [day - pd.Timedelta(weeks=i) for i in range(1, n_days + 1)]
        if prior[-1] < days[0]:
            continue
        cur = d[d["period"] == day].groupby(["zone", "band", "provider"])[["n", "late"]].sum()
        base = d[d["period"].isin(prior)].groupby(["zone", "band", "provider"])[["n", "late"]].sum()
        m = base.rename(columns={"n": "n0", "late": "late0"}).join(
            cur.rename(columns={"n": "n1", "late": "late1"}), how="outer").fillna(0).reset_index()
        r = decompose(m).as_dict()
        out.append({"day": day, **r})
    return pd.DataFrame(out)


def search_city_days(days: pd.DataFrame) -> dict:
    d = days.copy()
    d["raw_pp"], d["within_pp"], d["mix_pp"] = 100 * d["raw_change"], 100 * d["within"], 100 * d["mix"]
    d["class"] = [classify(r, w) for r, w in zip(d["raw_pp"], d["within_pp"])]
    alerts = d[d["class"] != "no alert"]
    rev = alerts[alerts["class"] == "reversal"].sort_values("raw_pp", ascending=False)
    return {"days_searched": int(len(d)), "alert_days": int(len(alerts)),
            "counts": alerts["class"].value_counts().to_dict(),
            "strongest_reversal": rev.head(1).to_dict("records"),
            "largest_rise": d.sort_values("raw_pp", ascending=False).head(1).to_dict("records")}


def verdict(raw_pp: float, within_pp: float, within_lower_pp: float) -> dict:
    """The action a reviewer can take, from the raw change, the mix-held change and its lower bound."""
    cls = classify(raw_pp, within_pp)
    if within_lower_pp >= C.MATERIAL_EFFECT_PP:
        action = "Investigate"
        why = (f"Comparable hours and providers got worse by {within_pp:.1f} points "
               f"(at least {within_lower_pp:.1f} at the lower bound).")
    elif cls in ("reversal", "attenuation"):
        action = "Hold"
        why = (f"Most of the {raw_pp:.1f}-point rise comes from more rides in usually slower "
               f"hours or providers; held at the old mix the change is {within_pp:+.1f} points.")
    else:
        action = "Watch"
        why = "The mix-held change is positive but too uncertain to assign a review this week."
    return {"class": cls, "action": action, "why": why}


def zone_detail(cells: pd.DataFrame, zone: int, week: pd.Timestamp) -> dict:
    """Everything the Challenge view shows for one zone-week: cells, decomposition, trend."""
    from .weekly import week_pairs
    pairs = week_pairs(cells, week)
    z = pairs[pairs["zone"] == zone].copy()
    d = decompose(z)
    z["rate0"] = np.where(z["n0"] >= C.SUPPRESS_BELOW, z["late0"] / z["n0"].where(z["n0"] > 0), np.nan)
    z["rate1"] = np.where(z["n1"] >= C.SUPPRESS_BELOW, z["late1"] / z["n1"].where(z["n1"] > 0), np.nan)
    trend = (cells[(cells["zone"] == zone) & (cells["period"] <= week)
                   & (cells["period"] > week - pd.Timedelta(weeks=C.WEEKLY_BASELINE_WEEKS + 1))]
             .groupby("period")[["n", "late"]].sum().reset_index())
    trend["share"] = trend["late"] / trend["n"]
    return {"decomposition": d.as_dict(), "cells": z, "trend": trend}


def grouping_check(cells: pd.DataFrame, week: pd.Timestamp, zone_info: pd.DataFrame) -> pd.DataFrame:
    """City-wide decomposition for one week at three groupings, to show how the split depends
    on the cells chosen: zone x band x provider, borough x band x provider, band x provider."""
    from .weekly import week_pairs
    p = week_pairs(cells, week).merge(zone_info[["zone", "borough"]], on="zone", how="left")
    p["city"] = "NYC"
    rows = []
    for label, cell in [("zone x band x provider", ["zone", "band", "provider"]),
                        ("borough x band x provider", ["borough", "band", "provider"]),
                        ("band x provider", ["band", "provider"])]:
        r = decompose_groups(p, ["city"], cell).iloc[0].to_dict()
        rows.append({"grouping": label, **r})
    return pd.DataFrame(rows)

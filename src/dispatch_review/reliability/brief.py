"""One-page operations brief (HTML, print-ready) built only from the saved reliability results."""
from __future__ import annotations

import html

import numpy as np
import pandas as pd

from . import challenge
from . import contract as C

CSS = """
@page { size: letter; margin: 0.5in; }
* { box-sizing: border-box; }
body { font-family: -apple-system, "Segoe UI", Roboto, Arial, sans-serif; color: #191919; margin: 0;
       font-size: 12.5px; line-height: 1.45; max-width: 7.5in; }
h1 { font-size: 20px; margin: 0 0 2px; } h2 { font-size: 14px; margin: 16px 0 6px; }
.sub { color: #555; margin: 0 0 12px; }
.kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }
.kpi { border: 1px solid #ddd; border-radius: 6px; padding: 8px; }
.kpi b { display: block; font-size: 18px; } .kpi span { color: #555; font-size: 11px; }
table { border-collapse: collapse; width: 100%; font-size: 11.5px; }
th, td { border-bottom: 1px solid #e5e5e5; padding: 4px 6px; text-align: left; vertical-align: top; }
th { color: #555; font-weight: 600; } td.n { text-align: right; font-variant-numeric: tabular-nums; }
.note { color: #555; font-size: 11px; } .decision { border-left: 4px solid #257de0; padding: 6px 10px; background: #f5f8fc; }
.wide { overflow-x: auto; }
@media (max-width: 600px) { .kpis { grid-template-columns: repeat(2, 1fr); } }
@media print { .decision { background: none; } }
"""


def _pp(x):
    return "n/a" if x is None or pd.isna(x) else f"{100 * x:+.1f}"


def _pct(x):
    return "n/a" if x is None or pd.isna(x) else f"{100 * x:.1f}%"


def render_brief(R: dict, cand: pd.DataFrame, picks: pd.DataFrame, week=None) -> str:
    rep = R["replay"]
    challenger = rep["chosen_on_dev"]["challenger"]
    chosen = recommended(rep)   # the table shows the ranking the decision recommends
    cand = cand.copy()
    cand["week"] = pd.to_datetime(cand["week"])
    picks = picks.copy()
    picks["week"] = pd.to_datetime(picks["week"])
    week = pd.Timestamp(week) if week is not None else cand["week"].max()
    cw = cand[cand["week"] == week].set_index("zone")
    zs = picks_for(chosen, cand, week)
    p = pd.DataFrame({"rank": range(1, len(zs) + 1), "zone": zs})
    city = next((c for c in R["city_weeks"] if c["week"] == str(week.date())), None)
    rows = []
    for r in p.sort_values("rank").itertuples():
        z = cw.loc[r.zone]
        lo = (z["excess_late"] - 1.28 * z["excess_se"]) / z["n1"]
        v = challenge.verdict(100 * z["raw_change"], 100 * z["within"], 100 * lo)
        rows.append(f"<tr><td>{int(r.rank)}</td><td>{html.escape(str(z['zone_name']))}<br><span class='note'>"
                    f"{html.escape(str(z['borough']))}</span></td><td class='n'>{int(z['n1']):,}</td>"
                    f"<td class='n'>{_pct(z['share1'])}</td><td class='n'>{_pp(z['raw_change'])}</td>"
                    f"<td class='n'>{_pp(z['mix'])}</td><td class='n'>{_pp(z['within'])}</td>"
                    f"<td class='n'>{z['excess_late']:,.0f}</td><td>{v['action']}</td></tr>")
    table = ("<p>No zone cleared the bar this week, so no investigation is assigned.</p>" if not rows else
             "<div class='wide'><table><thead><tr><th>#</th><th>Zone</th><th>Rides</th><th>Late</th><th>Raw pts</th><th>Mix pts</th>"
             "<th>Like-for-like pts</th><th>Extra late rides</th><th>Action</th></tr></thead><tbody>"
             + "".join(rows) + "</tbody></table></div>")
    hold = {r["method"]: r for r in rep["holdout"]}
    strongest = rep["strongest_credible_baseline_on_holdout"]
    kpis = "".join([
        f"<div class='kpi'><b>{_pp(city['raw_change']) if city else 'n/a'}</b><span>city change vs 8 prior weeks (pts)</span></div>",
        f"<div class='kpi'><b>{_pp(city['within']) if city else 'n/a'}</b><span>like-for-like change (pts)</span></div>",
        f"<div class='kpi'><b>{100 * hold[chosen]['capture']:.0f}%</b><span>holdout capture, ranking shown</span></div>",
        f"<div class='kpi'><b>{rep['holdout_ratio_challenger_vs_strongest']:.2f}x</b><span>vs strongest simple ranking ({html.escape(label(strongest))})</span></div>",
    ])
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Late-pickup brief, week of {week:%d %b %Y}</title>
<style>{CSS}</style></head><body>
<h1>Late pickups: week of {week:%d %B %Y}</h1>
<p class="sub">Monday 8 AM review. Late = more than 10 minutes from request to pickup (hypothetical rule). Five
investigations per week (hypothetical capacity). NYC TLC High Volume FHV trip records; a historical replay.</p>
<div class="kpis">{kpis}</div>
<h2>This week's investigations</h2>{table}
<p class="note">Like-for-like = change within the same time band and provider, with ride mix held at its baseline shares.
Extra late rides = late pickups above each cell's 8-week rate. Ranking shown: {html.escape(label(chosen))}{" (mix-adjusted, settings frozen on development weeks)" if chosen == challenger else " (the simple ranking the decision recommends)"}.</p>
<h2>Decision</h2><div class="decision">{_decision(rep)}</div>
<h2>What this cannot tell you</h2>
<p class="note">Trip records show waits, not causes: no driver supply, no cancelled or unfulfilled requests, no weather or events.
An investigation's benefit is not measured. Zone-week searches are exploratory.</p>
</body></html>"""


LABELS = {"last_week_excess": "last week's extra late rides", "highest_volume": "highest ride volume",
          "highest_late_share": "highest late share", "largest_raw_jump": "largest raw jump"}


def label(method: str) -> str:
    return LABELS.get(method, method.replace("_", " "))


def picks_for(method: str, cand: pd.DataFrame, week) -> list[int]:
    """The five a method assigns for any week, including the latest one, which the replay cannot
    score yet. Same function and seed as the replay, so a scored week gives the same picks."""
    from . import replay
    m = next((g for g in replay.GRID if g.name == method), method)
    c = cand[pd.to_datetime(cand["week"]) == pd.Timestamp(week)]
    rng = np.random.default_rng([C.RANDOM_SEED, int(pd.Timestamp(week).strftime("%Y%m%d")), C.REVIEWS_PER_WEEK])
    return replay.pick(c, m, C.REVIEWS_PER_WEEK, rng)


def recommended(rep: dict) -> str:
    """Which ranking the decision recommends. A ranking wins only when the paired 90% interval of
    its weekly difference excludes zero; with no credible winner, keep the simple rule that was
    frozen on development weeks (chosen without looking at the holdout)."""
    lo, hi = rep["bootstrap_vs_strongest"]["diff_ci90"]
    if lo > 0:
        return rep["chosen_on_dev"]["challenger"]
    if hi < 0:
        return rep["strongest_credible_baseline_on_holdout"]
    return rep["chosen_on_dev"]["frozen_baseline"]


def _decision(rep: dict) -> str:
    ratio = rep["holdout_ratio_challenger_vs_strongest"]
    b = rep["bootstrap_vs_strongest"]
    strongest = label(rep["strongest_credible_baseline_on_holdout"])
    frozen = label(rep["chosen_on_dev"]["frozen_baseline"])
    same = rep.get("holdout_ratio_challenger_vs_frozen") == 1.0
    rec = recommended(rep)
    if rec == rep["chosen_on_dev"]["challenger"]:
        return (f"Use the mix-adjusted ranking. On the {b['weeks']} locked holdout weeks it captured {ratio:.2f}x the next-week "
                f"excess of the strongest simple ranking ({strongest}), and the paired 90% interval is above zero.")
    if rec == rep["strongest_credible_baseline_on_holdout"]:
        return (f"Use the simple ranking ({strongest}). The mix-adjusted ranking captured {ratio:.2f}x of it on the "
                f"holdout, and the paired 90% interval is below zero.")
    return (f"Hold: no ranking showed a credible difference. The mix-adjusted ranking captured {ratio:.2f}x the strongest "
            f"simple ranking ({strongest}) on the {b['weeks']} holdout weeks, with a paired 90% interval of "
            f"{b['ratio_ci90'][0]:.2f}x to {b['ratio_ci90'][1]:.2f}x. Keep the simple rule picked on development weeks "
            f"({frozen})" + (", which the mix-adjusted ranking matched on the holdout." if same else ".") +
            " Use the mix split as a check on each pick, not as the ranking.")

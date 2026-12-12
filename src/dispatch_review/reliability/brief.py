"""One-page operations brief (HTML, print-ready) built only from the saved reliability results."""
from __future__ import annotations

import html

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
@media (max-width: 600px) { .kpis { grid-template-columns: repeat(2, 1fr); } }
@media print { .decision { background: none; } }
"""


def _pp(x):
    return "n/a" if x is None or pd.isna(x) else f"{100 * x:+.1f}"


def _pct(x):
    return "n/a" if x is None or pd.isna(x) else f"{100 * x:.1f}%"


def render_brief(R: dict, cand: pd.DataFrame, picks: pd.DataFrame, week=None) -> str:
    rep = R["replay"]
    chosen = rep["chosen_on_dev"]["challenger"]
    cand = cand.copy()
    cand["week"] = pd.to_datetime(cand["week"])
    picks = picks.copy()
    picks["week"] = pd.to_datetime(picks["week"])
    week = pd.Timestamp(week) if week is not None else picks["week"].max()
    cw = cand[cand["week"] == week].set_index("zone")
    p = picks[(picks["week"] == week) & (picks["k"] == C.REVIEWS_PER_WEEK) & (picks["method"] == chosen)]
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
                    f"<td class='n'>{z['excess_late']:.0f}</td><td>{v['action']}</td></tr>")
    table = ("<p>No zone cleared the bar this week, so no investigation is assigned.</p>" if not rows else
             "<table><thead><tr><th>#</th><th>Zone</th><th>Rides</th><th>Late</th><th>Raw pts</th><th>Mix pts</th>"
             "<th>Like-for-like pts</th><th>Extra late rides</th><th>Action</th></tr></thead><tbody>"
             + "".join(rows) + "</tbody></table>")
    hold = {r["method"]: r for r in rep["holdout"]}
    strongest = rep["strongest_credible_baseline_on_holdout"]
    kpis = "".join([
        f"<div class='kpi'><b>{_pp(city['raw_change']) if city else 'n/a'}</b><span>city change vs 8 prior weeks (pts)</span></div>",
        f"<div class='kpi'><b>{_pp(city['within']) if city else 'n/a'}</b><span>like-for-like change (pts)</span></div>",
        f"<div class='kpi'><b>{100 * hold[chosen]['capture']:.0f}%</b><span>holdout capture, ranking used</span></div>",
        f"<div class='kpi'><b>{rep['holdout_ratio_challenger_vs_strongest']:.2f}x</b><span>vs strongest simple ranking ({html.escape(strongest)})</span></div>",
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
Extra late rides = late pickups above each cell's 8-week rate. Ranking: {html.escape(chosen)}, frozen on development weeks.</p>
<h2>Decision</h2><div class="decision">{_decision(rep)}</div>
<h2>What this cannot tell you</h2>
<p class="note">Trip records show waits, not causes: no driver supply, no cancelled or unfulfilled requests, no weather or events.
An investigation's benefit is not measured. Zone-week searches are exploratory.</p>
</body></html>"""


def _decision(rep: dict) -> str:
    ratio = rep["holdout_ratio_challenger_vs_strongest"]
    lo = rep["bootstrap_vs_strongest"]["diff_ci90"][0]
    if ratio > 1 and lo > 0:
        return (f"Use the mix-adjusted ranking. On the 12 locked holdout weeks it captured {ratio:.2f}x the next-week "
                "excess of the strongest simple ranking, and the paired 90% interval is above zero.")
    if ratio >= 1:
        return (f"Hold. The mix-adjusted ranking captured {ratio:.2f}x the strongest simple ranking on the holdout, "
                "but the paired interval includes no difference, so the simpler ranking is as defensible.")
    return (f"Keep the simple ranking ({rep['strongest_credible_baseline_on_holdout']}). The mix-adjusted ranking "
            f"captured {ratio:.2f}x of it on the holdout.")

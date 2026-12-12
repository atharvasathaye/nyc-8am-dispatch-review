"""The 8 AM Dispatch Review: Streamlit pages (entry point: app/streamlit_app.py).

Reads the DuckDB warehouse built by `python -m dispatch_review.pipeline build` (path from
DR_WAREHOUSE, default data/warehouse/dispatch.duckdb) and the result files in reports/results.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dispatch_review import config as cfg  # noqa: E402
from dispatch_review.agent import sqlguard  # noqa: E402
from dispatch_review.agent.tools import ACTIONS, DAYPARTS, DRIVER_LABELS  # noqa: E402

# Reference palette (validated light-mode steps; see docs/dashboard.md)
BLUE, ORANGE, AQUA, YELLOW = "#257de0", "#f47230", "#00b894", "#f2a600"
GRAY, INK, INK2 = "#9c9c9c", "#191919", "#666666"
CRITICAL = "#dc3c3d"
DIVERGING = [[0.0, "#1757ac"], [0.5, "#efefef"], [1.0, "#c42b2c"]]
SEQUENTIAL = ["#cce3fd", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e"]
DAYPART_ORDER = list(DAYPARTS)
DP_LABEL = {k: f"{k.replace('_', ' ')} ({v})" for k, v in DAYPARTS.items()}

# ---------------------------------------------------------------------------------------------
# data access
# ---------------------------------------------------------------------------------------------
@st.cache_resource
def connection():
    path = Path(os.environ.get("DR_WAREHOUSE") or cfg.WAREHOUSE_PATH)
    if not path.exists():
        return None
    return sqlguard.agent_connection(str(path))


@st.cache_data(show_spinner=False)
def q(sql: str, params: tuple = ()) -> pd.DataFrame:
    return connection().cursor().execute(sql, list(params)).df()


@st.cache_data(show_spinner=False)
def results(name: str):
    for p in [ROOT / "reports" / "results" / name, Path(os.environ.get("DR_RESULTS_DIR", "")) / name]:
        if p.is_file():
            return json.loads(p.read_text())
    return None


@st.cache_data(show_spinner=False)
def dbt_vars() -> dict:
    return yaml.safe_load((ROOT / "dbt" / "dbt_project.yml").read_text())["vars"]


def coverage():
    return q("""select min(request_date) as first, max(request_date) as last,
                       (select max(request_date) from reporting.rpt_zone_daypart_problems) as last_review
                from reporting.rpt_city_daily""").iloc[0].map(lambda x: pd.Timestamp(x).date())


def style(fig, height=320, legend=True):
    # Title sits at the top left, the legend on its own row just above the plot,
    # and automargin keeps tick labels from being clipped.
    fig.update_layout(height=height, margin=dict(l=8, r=8, t=72 if legend else 44, b=8),
                      plot_bgcolor="white", paper_bgcolor="white",
                      font=dict(color=INK, size=13), hoverlabel=dict(bgcolor="white", font_color=INK),
                      title=dict(x=0, xanchor="left", y=0.98, yanchor="top", font=dict(size=15)),
                      showlegend=legend,
                      legend=dict(orientation="h", y=1.0, yanchor="bottom", x=0, xanchor="left", title=None))
    fig.update_xaxes(showgrid=False, linecolor="#d9d9d9", tickfont=dict(color=INK2), automargin=True)
    fig.update_yaxes(gridcolor="#efefef", zeroline=False, tickfont=dict(color=INK2), automargin=True)
    return fig


def fmt(x, d=1, suffix=""):
    return "n/a" if x is None or pd.isna(x) else f"{x:,.{d}f}{suffix}"


# ---------------------------------------------------------------------------------------------
# pages
# ---------------------------------------------------------------------------------------------
def page_overview():
    d = st.session_state.date
    st.title("The 8 AM Dispatch Review")
    st.caption(f"Service date {d:%A %d %B %Y}. Everything here is computed only from trips requested on or before this "
               "date, as it would have been at 8 AM the next morning.")
    city = q("""select sum(n_requests) as req, sum(wait_mean_min * n_valid_wait) / nullif(sum(n_valid_wait), 0) as wait,
                       sum(long_wait_share * n_valid_wait) / nullif(sum(n_valid_wait), 0) as long_share,
                       sum(n_flagged_cells) as flagged
                from reporting.rpt_city_daily where request_date = ?""", (d,)).iloc[0]
    base = q("""select sum(wait_mean_min * n_valid_wait) / nullif(sum(n_valid_wait), 0) as wait,
                       sum(n_requests) / nullif(count(distinct request_date), 0) as req,
                       sum(long_wait_share * n_valid_wait) / nullif(sum(n_valid_wait), 0) as long_share
                from reporting.rpt_city_daily
                where request_date in (?::date - 7, ?::date - 14, ?::date - 21, ?::date - 28)""", (d, d, d, d)).iloc[0]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Requests", fmt(city.req, 0),
              None if pd.isna(base.req) else f"{(city.req / base.req - 1) * 100:+.1f}% vs same weekday",
              delta_color="off")
    c2.metric("Mean wait", fmt(city.wait, 2, " min"),
              None if pd.isna(base.wait) else f"{city.wait - base.wait:+.2f} min vs same weekday", delta_color="inverse")
    c3.metric("Waited 10+ min", fmt(city.long_share * 100, 1, "%"),
              None if pd.isna(base.long_share) else f"{(city.long_share - base.long_share) * 100:+.1f} pts",
              delta_color="inverse")
    c4.metric("Problems flagged", fmt(city.flagged, 0))

    st.subheader("Investigate first")
    top = q("""select priority_rank as rank, zone_name as zone, borough, daypart, wait_mean_min, base_wait_mean_min,
                      mix_effect_min, performance_effect_min, performance_z, excess_rider_minutes, primary_driver
               from reporting.rpt_daily_priorities where review_for_date = ? and priority_rank <= 5
               order by priority_rank""", (d,))
    if top.empty:
        st.success("Nothing passed the flag thresholds on this date.")
    else:
        top["daypart"] = top["daypart"].map(DP_LABEL)
        top["likely driver"] = top.pop("primary_driver").map(DRIVER_LABELS)
        st.dataframe(top.rename(columns={"wait_mean_min": "wait (min)", "base_wait_mean_min": "baseline (min)",
                                         "mix_effect_min": "from demand mix", "performance_effect_min": "from performance",
                                         "performance_z": "z", "excess_rider_minutes": "extra rider-min"}),
                     hide_index=True, width="stretch",
                     column_config={c: st.column_config.NumberColumn(format="%.1f") for c in
                                    ["wait (min)", "baseline (min)", "from demand mix", "from performance", "z"]}
                     | {"extra rider-min": st.column_config.NumberColumn(format="%.0f")})

    daily = q("""select request_date, sum(wait_mean_min * n_valid_wait) / nullif(sum(n_valid_wait), 0) as wait,
                        sum(n_flagged_cells) as flagged
                 from reporting.rpt_city_daily group by 1 order by 1""")
    left, right = st.columns([3, 2])
    with left:
        fig = go.Figure(go.Scatter(x=daily.request_date, y=daily.wait, mode="lines", line=dict(color=BLUE, width=2),
                                   name="Citywide mean wait", hovertemplate="%{x|%a %d %b}: %{y:.2f} min<extra></extra>"))
        sel = daily[daily.request_date == pd.Timestamp(d)]
        fig.add_trace(go.Scatter(x=sel.request_date, y=sel.wait, mode="markers", name="Selected date",
                                 marker=dict(size=10, color=BLUE, line=dict(color="white", width=2)), hoverinfo="skip"))
        fig.update_layout(title="Citywide mean wait by day (min)")
        st.plotly_chart(style(fig, legend=False), width="stretch")
    with right:
        fig = go.Figure(go.Bar(x=daily.request_date, y=daily.flagged, marker_color=BLUE, name="Problems flagged",
                               hovertemplate="%{x|%a %d %b}: %{y} flagged<extra></extra>"))
        fig.update_layout(title="Problems flagged per day", bargap=0.15, yaxis_dtick=1)
        st.plotly_chart(style(fig, legend=False), width="stretch")


def page_priorities():
    d = st.session_state.date
    st.title("Priority list")
    v = dbt_vars()
    st.caption(f"Priority score = {v['w_severity']} x severity + {v['w_volume']} x affected volume + "
               f"{v['w_persistence']} x persistence + {v['w_confidence']} x statistical confidence. "
               "Only performance-driven increases (demand mix held fixed) can be flagged.")
    p = q("""select * from reporting.rpt_daily_priorities where review_for_date = ? order by priority_rank""", (d,))
    if p.empty:
        st.success(f"Nothing passed the flag thresholds on {d}.")
        return
    p["label"] = p["priority_rank"].astype(str) + ". " + p["zone_name"] + " · " + p["daypart"].str.replace("_", " ")
    comp = pd.DataFrame({
        "label": p["label"].repeat(4).values,
        "component": ["severity", "volume", "persistence", "confidence"] * len(p),
        "points": [x for _, r in p.iterrows() for x in (v["w_severity"] * r.severity_score, v["w_volume"] * r.volume_score,
                                                        v["w_persistence"] * r.persistence_score,
                                                        v["w_confidence"] * r.confidence_score)]})
    fig = px.bar(comp, y="label", x="points", color="component", orientation="h",
                 color_discrete_sequence=[BLUE, ORANGE, AQUA, YELLOW],
                 category_orders={"label": list(p["label"])})
    fig.update_traces(marker_line_color="white", marker_line_width=2,
                      hovertemplate="%{y}<br>%{fullData.name}: %{x:.3f} points<extra></extra>")
    fig.update_layout(title="What makes up each score", xaxis_title="score points", yaxis_title=None)
    st.plotly_chart(style(fig, height=120 + 34 * len(p)), width="stretch")
    show = p[["priority_rank", "zone_name", "borough", "daypart", "priority_score", "wait_mean_min", "base_wait_mean_min",
              "performance_effect_min", "mix_effect_min", "performance_z", "flagged_days_in_window", "n_valid_wait",
              "primary_driver"]].copy()
    show["action"] = show["primary_driver"].map(ACTIONS)
    show["primary_driver"] = show["primary_driver"].map(DRIVER_LABELS)
    st.dataframe(show, hide_index=True, width="stretch")
    st.download_button("Download this list (CSV)", show.to_csv(index=False), f"priorities_{d}.csv", "text/csv")


def _problem_picker(d):
    p = q("""select priority_rank, location_id, zone_name, daypart from reporting.rpt_daily_priorities
             where review_for_date = ? order by priority_rank""", (d,))
    zones = q("select location_id, zone_name, borough from marts.dim_zone where not is_unknown order by zone_name")
    mode = st.radio("Look at", ["a flagged problem", "any zone and daypart"], horizontal=True,
                    index=0 if len(p) else 1)
    if mode == "a flagged problem" and len(p):
        opts = {f"{r.priority_rank}. {r.zone_name}, {DP_LABEL[r.daypart]}": (r.location_id, r.daypart)
                for r in p.itertuples()}
        return opts[st.selectbox("Problem", list(opts))]
    c1, c2 = st.columns(2)
    names = dict(zip(zones.zone_name + " (" + zones.borough + ")", zones.location_id))
    loc = names[c1.selectbox("Zone", list(names))]
    dp = c2.selectbox("Daypart", DAYPART_ORDER, format_func=DP_LABEL.get)
    return loc, dp


def page_root_cause():
    d = st.session_state.date
    st.title("Root cause")
    loc, dp = _problem_picker(d)
    r = q("""select * from reporting.rpt_zone_daypart_problems where request_date = ? and location_id = ? and daypart = ?""",
          (d, int(loc), dp))
    if r.empty:
        st.info("No trips for this zone and daypart on this date.")
        return
    r = r.iloc[0]
    st.subheader(f"{r.zone_name} ({r.borough}), {DP_LABEL[dp]}, {d}")
    if pd.isna(r.excess_wait_min):
        st.warning("Not enough baseline history to split the change into demand mix and performance.")
    else:
        fig = go.Figure(go.Waterfall(
            orientation="v", measure=["absolute", "relative", "relative", "total"],
            x=["Baseline<br>(same weekday, 4 wks)", "Demand mix", "Performance", "Actual"],
            y=[r.base_wait_mean_min, r.mix_effect_min, r.performance_effect_min, 0],
            text=[fmt(r.base_wait_mean_min, 2), f"{r.mix_effect_min:+.2f}", f"{r.performance_effect_min:+.2f}",
                  fmt(r.wait_mean_min, 2)], textposition="outside",
            increasing=dict(marker=dict(color=CRITICAL)), decreasing=dict(marker=dict(color=BLUE)),
            totals=dict(marker=dict(color=GRAY)), connector=dict(line=dict(color="#d9d9d9", width=1))))
        fig.update_layout(title="Mean wait (min): where the change came from")
        left, right = st.columns([3, 2])
        left.plotly_chart(style(fig, legend=False), width="stretch")
        with right:
            st.metric("Performance effect", f"{r.performance_effect_min:+.2f} min", f"z = {r.performance_z:.1f}",
                      delta_color="off")
            st.metric("Demand mix effect", f"{r.mix_effect_min:+.2f} min")
            st.metric("Extra rider-minutes", fmt(r.excess_rider_minutes, 0))
            if r.is_flagged:
                pr = q("""select primary_driver from reporting.rpt_daily_priorities
                          where review_for_date = ? and location_id = ? and daypart = ?""", (d, int(loc), dp))
                if len(pr):
                    drv = pr.iloc[0, 0]
                    st.markdown(f"**Likely driver:** {DRIVER_LABELS[drv]}  \n**Action:** {ACTIONS[drv]}")
            else:
                st.markdown("Not flagged on this date.")

    sig = pd.DataFrame([
        ("Request to driver arrival", r.dispatch_mean_min, r.base_dispatch_mean_min, "min"),
        ("Driver arrival to pickup", r.boarding_mean_min, r.base_boarding_mean_min, "min"),
        ("Nearby dropoffs per request (supply proxy)", r.supply_ratio, r.base_supply_ratio, "ratio"),
        ("Requests", r.n_requests, r.base_requests_per_day, "count"),
        ("Fare per mile", r.fare_per_mile, r.base_fare_per_mile, "$"),
    ], columns=["signal", "this day", "baseline", "unit"])
    sig["change"] = sig["this day"] - sig["baseline"]
    st.markdown("**Supporting signals**")
    st.dataframe(sig, hide_index=True, width="stretch",
                 column_config={c: st.column_config.NumberColumn(format="%.2f") for c in ["this day", "baseline", "change"]})
    if r.on_scene_coverage is not None and not pd.isna(r.on_scene_coverage):
        st.caption(f"On-scene times were recorded for {r.on_scene_coverage:.0%} of trips (some companies don't report "
                   f"them), so the dispatch/boarding split covers those trips only. Rain in the daypart: "
                   f"{fmt(r.precip_mm, 1)} mm.")

    h = q("""select request_date, wait_mean_min, base_wait_mean_min, is_flagged
             from reporting.rpt_zone_daypart_problems
             where location_id = ? and daypart = ? and request_date between ?::date - 41 and ?
             order by request_date""", (int(loc), dp, d, d))
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=h.request_date, y=h.base_wait_mean_min, name="Baseline", mode="lines",
                             line=dict(color=GRAY, width=2, dash="dot"), hovertemplate="%{x|%a %d %b}: %{y:.2f} min"))
    fig.add_trace(go.Scatter(x=h.request_date, y=h.wait_mean_min, name="Actual", mode="lines",
                             line=dict(color=BLUE, width=2), hovertemplate="%{x|%a %d %b}: %{y:.2f} min"))
    f = h[h.is_flagged]
    fig.add_trace(go.Scatter(x=f.request_date, y=f.wait_mean_min, name="Flagged", mode="markers",
                             marker=dict(color=CRITICAL, size=10, symbol="diamond", line=dict(color="white", width=2)),
                             hovertemplate="%{x|%a %d %b}: flagged<extra></extra>"))
    fig.update_layout(title="Last six weeks, same zone and daypart (mean wait, min)", hovermode="x unified")
    st.plotly_chart(style(fig), width="stretch")


def page_geography():
    d = st.session_state.date
    st.title("Geography")
    c1, c2 = st.columns(2)
    dp = c1.selectbox("Daypart", DAYPART_ORDER, format_func=DP_LABEL.get, index=DAYPART_ORDER.index("am_peak"))
    measure = c2.radio("Colour by", ["performance effect", "mean wait"], horizontal=True)
    g = q("""select p.zone_name, p.borough, p.n_requests, p.wait_mean_min, p.base_wait_mean_min,
                    p.performance_effect_min, p.is_flagged, z.lon, z.lat
             from reporting.rpt_zone_daypart_problems p join marts.dim_zone z using (location_id)
             where p.request_date = ? and p.daypart = ? and z.lon is not null""", (d, dp))
    if g.empty:
        st.info("No zone data for this date and daypart.")
        return
    if measure == "performance effect":
        lim = max(1.0, float(g.performance_effect_min.abs().quantile(0.98) or 1))
        fig = px.scatter_map(g, lat="lat", lon="lon", size="n_requests", color="performance_effect_min",
                             color_continuous_scale=DIVERGING, range_color=(-lim, lim), size_max=22, zoom=9.3,
                             hover_name="zone_name", hover_data={"borough": True, "wait_mean_min": ":.2f",
                                                                 "base_wait_mean_min": ":.2f",
                                                                 "performance_effect_min": ":+.2f", "n_requests": ":,",
                                                                 "lat": False, "lon": False},
                             map_style="carto-positron")
        fig.update_layout(coloraxis_colorbar=dict(title="min vs<br>expected"))
    else:
        fig = px.scatter_map(g, lat="lat", lon="lon", size="n_requests", color="wait_mean_min",
                             color_continuous_scale=SEQUENTIAL, size_max=22, zoom=9.3, hover_name="zone_name",
                             hover_data={"borough": True, "wait_mean_min": ":.2f", "n_requests": ":,",
                                         "lat": False, "lon": False}, map_style="carto-positron")
        fig.update_layout(coloraxis_colorbar=dict(title="mean wait<br>(min)"))
    fig.update_layout(height=560, margin=dict(l=0, r=0, t=0, b=0))
    st.plotly_chart(fig, width="stretch")
    st.caption("Points are taxi-zone centroids, sized by requests. Red means slower than expected for the same demand mix; "
               "blue means faster. Map tiles load from CARTO in your browser.")
    b = (g.assign(w=g.wait_mean_min * g.n_requests).groupby("borough", as_index=False)
         .agg(requests=("n_requests", "sum"), w=("w", "sum"), flagged=("is_flagged", "sum")))
    b["mean wait (min)"] = b.w / b.requests
    st.dataframe(b.drop(columns="w").sort_values("mean wait (min)", ascending=False), hide_index=True,
                 width="stretch", column_config={"mean wait (min)": st.column_config.NumberColumn(format="%.2f")})


def page_trends():
    st.title("Trends")
    cov = coverage()
    zones = q("select location_id, zone_name, borough from marts.dim_zone where not is_unknown order by zone_name")
    names = dict(zip(zones.zone_name + " (" + zones.borough + ")", zones.location_id))
    c1, c2, c3 = st.columns([2, 1, 2])
    loc = names[c1.selectbox("Zone", list(names))]
    dp = c2.selectbox("Daypart", ["all"] + DAYPART_ORDER, format_func=lambda x: "all dayparts" if x == "all" else DP_LABEL[x])
    end = st.session_state.date
    start = max(cov["first"], end - dt.timedelta(days=55))
    rng = c3.date_input("Dates", (start, end), min_value=cov["first"], max_value=cov["last"])
    if not isinstance(rng, tuple) or len(rng) != 2:
        return
    a, b = rng
    dp_filter = "" if dp == "all" else "and h.daypart = ?"
    params = (int(loc), a, b) + (() if dp == "all" else (dp,))
    daily = q(f"""select f.request_date, sum(f.n_requests) as requests,
                         sum(f.sum_wait_s) / 60.0 / nullif(sum(f.n_valid_wait), 0) as wait
                  from marts.fct_zone_hour f join marts.dim_hour h using (hour_of_day)
                  where f.location_id = ? and f.request_date between ? and ? {dp_filter}
                  group by 1 order by 1""", params)
    if daily.empty:
        st.info("No trips in this range.")
        return
    left, right = st.columns(2)
    fig = go.Figure(go.Scatter(x=daily.request_date, y=daily.wait, mode="lines", line=dict(color=BLUE, width=2),
                               hovertemplate="%{x|%a %d %b}: %{y:.2f} min<extra></extra>"))
    fig.update_layout(title="Mean wait (min)")
    left.plotly_chart(style(fig, legend=False), width="stretch")
    fig = go.Figure(go.Scatter(x=daily.request_date, y=daily.requests, mode="lines", line=dict(color=ORANGE, width=2),
                               hovertemplate="%{x|%a %d %b}: %{y:,} requests<extra></extra>"))
    fig.update_layout(title="Requests")
    right.plotly_chart(style(fig, legend=False), width="stretch")
    hm = q("""select dayname(request_date) as dow, isodow(request_date) as dow_n, hour_of_day,
                     sum(sum_wait_s) / 60.0 / nullif(sum(n_valid_wait), 0) as wait
              from marts.fct_zone_hour where location_id = ? and request_date between ? and ?
              group by 1, 2, 3 order by 2, 3""", (int(loc), a, b))
    grid = hm.pivot(index="dow", columns="hour_of_day", values="wait")
    grid = grid.loc[hm.drop_duplicates("dow").sort_values("dow_n")["dow"]]
    fig = go.Figure(go.Heatmap(z=grid.values, x=grid.columns, y=grid.index, colorscale=SEQUENTIAL, xgap=2, ygap=2,
                               colorbar=dict(title="min"), hovertemplate="%{y} %{x}:00: %{z:.2f} min<extra></extra>"))
    fig.update_layout(title="Mean wait by weekday and hour of request", xaxis_title="hour", yaxis_autorange="reversed")
    st.plotly_chart(style(fig, height=340, legend=False), width="stretch")


def page_agent():
    from dispatch_review.agent import Agent

    st.title("Ask the data")
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY"))
    provider = st.radio("Answer with", ["offline planner", "Claude"], horizontal=True, index=1 if has_key else 0,
                        help="The offline planner is deterministic and needs no API key. Claude needs ANTHROPIC_API_KEY. "
                             "Both use the same read-only tools, and every answer is checked against the query results "
                             "before it is shown.")
    st.caption("Try: \"What should we investigate first this morning?\", \"Why is number 2 on the list?\", "
               "\"How were citywide waits last week?\", or a SELECT on the reporting tables.")
    if "chat" not in st.session_state:
        st.session_state.chat = []
    for m in st.session_state.chat:
        with st.chat_message(m["role"]):
            st.markdown(m["text"])
    question = st.chat_input("Ask about pickup delays")
    if question:
        st.session_state.chat.append({"role": "user", "text": question})
        with st.chat_message("user"):
            st.markdown(question)
        agent = Agent(os.environ.get("DR_WAREHOUSE") or cfg.WAREHOUSE_PATH,
                      provider="claude" if provider == "Claude" else "offline")
        with st.spinner("Querying the warehouse"):
            ans = agent.ask(question)
        with st.chat_message("assistant"):
            st.markdown(ans.text.replace("\n", "  \n"))
            status = ("withheld: failed verification" if ans.withheld else
                      "verified against query results" if ans.verification and ans.verification.ok else "not verified")
            st.caption(f"{ans.provider} · {status} · {len(ans.evidence)} tool calls · {ans.seconds:.2f} s")
            if ans.provider.startswith("offline (") and agent.fallback_reason:
                st.caption(f"Claude was unavailable ({agent.fallback_reason}); answered with the offline planner.")
            with st.expander("Evidence"):
                for e in ans.evidence:
                    st.markdown(f"**{e.evidence_id} {e.tool}** `{json.dumps(e.args, default=str)}` · {len(e.rows)} rows")
                    if e.rows:
                        st.dataframe(pd.DataFrame(e.rows).head(20), hide_index=True, width="stretch")
        st.session_state.chat.append({"role": "assistant", "text": ans.text})


def page_briefing():
    from dispatch_review import briefing

    d = st.session_state.date
    st.title("Daily briefing")
    b = briefing.build(d.isoformat(), os.environ.get("DR_WAREHOUSE") or cfg.WAREHOUSE_PATH)
    if not b["verified"]:
        st.error("The briefing failed verification and is not shown: " + "; ".join(b["problems"]))
        return
    st.markdown(b["markdown"])
    st.download_button("Download (Markdown)", b["markdown"], f"briefing_{d}.md", "text/markdown")


def page_methods():
    st.title("Methods and evaluation")
    exp = results("experiments.json")
    ev = results("agent_eval.json")
    if exp is None and ev is None:
        st.info("Run `python -m dispatch_review.analytics.experiments` and `python -m dispatch_review.agent.evals "
                "--out reports/results/agent_eval.json` to fill this page.")
    if exp:
        if exp.get("synthetic"):
            st.warning("These results come from the synthetic test fixture, not real TLC data.")
        st.subheader("Expected-wait models (chronological test window)")
        w = exp["expected_wait_models"]["windows"]["test"]
        m = pd.DataFrame(w["models"]).sort_values("wmae_min")
        fig = go.Figure(go.Bar(x=m.wmae_min, y=m.model, orientation="h", marker_color=BLUE,
                               hovertemplate="%{y}: %{x:.3f} min<extra></extra>"))
        fig.add_vline(x=w["noise_floor_wmae_min"], line=dict(color=INK2, dash="dot"),
                      annotation_text="sampling-noise floor", annotation_position="top")
        fig.update_layout(title="Weighted mean absolute error of the expected mean wait (min)",
                          yaxis=dict(autorange="reversed"))
        st.plotly_chart(style(fig, height=320, legend=False), width="stretch")
        st.subheader("Planted-problem test (validation and test windows)")
        for win in ("validation", "test"):
            t = pd.DataFrame(exp["injection"][win]).drop(columns=["recall_by_delta"], errors="ignore")
            st.markdown(f"*{win}*")
            st.dataframe(t, hide_index=True, width="stretch")
        st.subheader("Sensitivity of the daily top 5")
        st.dataframe(pd.DataFrame(exp["sensitivity"]), hide_index=True, width="stretch")
        st.subheader("Scenarios")
        sc = exp["scenarios"]
        st.dataframe(pd.DataFrame(sc["lists"]).T, width="stretch")
    if ev:
        s = ev["summary"]
        st.subheader("AI agent evaluation")
        c = st.columns(4)
        c[0].metric("Cases", s["n_cases"])
        c[1].metric("Pass rate", f"{s['pass_rate']:.0%}")
        c[2].metric("Numerical accuracy", f"{s['numerical_accuracy']:.0%}")
        c[3].metric("Planted errors caught", f"{s['verifier_mutations']['detected']}/{s['verifier_mutations']['n']}")
        st.dataframe(pd.DataFrame(ev["cases"])[["id", "category", "question", "passed", "refused", "verified"]],
                     hide_index=True, width="stretch")


# ---------------------------------------------------------------------------------------------
PAGES = {"overview": ("Overview", page_overview), "priorities": ("Priority list", page_priorities),
         "root-cause": ("Root cause", page_root_cause), "geography": ("Geography", page_geography),
         "trends": ("Trends", page_trends), "ask": ("Ask the data", page_agent),
         "briefing": ("Daily briefing", page_briefing), "methods": ("Methods and evaluation", page_methods)}


def sidebar() -> bool:
    if connection() is None:
        st.title("The 8 AM Dispatch Review")
        st.error("No warehouse found. Build it with `python -m dispatch_review.pipeline build --snapshot` "
                 "(or set DR_WAREHOUSE).")
        return False
    cov = coverage()
    with st.sidebar:
        st.markdown("### 8 AM Dispatch Review")
        st.date_input("Service date", value=cov["last_review"], min_value=cov["first"], max_value=cov["last"], key="date")
        st.caption(f"Data covers {cov['first']} to {cov['last']}. NYC TLC High Volume FHV trip records.")
    return True


def main():
    st.set_page_config(page_title="8 AM Dispatch Review", layout="wide")
    import reliability_pages as rp

    sections = {"Late pickups": [st.Page(fn, title=title, url_path=key, default=(key == "monday"))
                                 for key, (title, fn) in rp.PAGES.items()]}
    if connection() is not None and sidebar():
        sections["Daily wait review (earlier version)"] = [st.Page(fn, title=title, url_path=key)
                                                           for key, (title, fn) in PAGES.items()]
    st.navigation(sections).run()


def render(key: str):
    """Render one page without navigation (used by the tests)."""
    import reliability_pages as rp

    if key in rp.PAGES:
        rp.PAGES[key][1]()
    elif sidebar():
        PAGES[key][1]()

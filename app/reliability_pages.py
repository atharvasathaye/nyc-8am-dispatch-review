"""Late-pickup pages: the 8 AM Monday screen, Challenge this alert, the replay, data trust,
a what-if calculator and the one-page operations brief.

They read only reports/results/reliability/ (written by `python -m dispatch_review.reliability.run`),
so they open in about a second without the warehouse."""
from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]

from dispatch_review.reliability import challenge  # noqa: E402
from dispatch_review.reliability import contract as C  # noqa: E402
from dispatch_review.reliability.brief import (  # noqa: E402
    label,
    picks_for,
    recommended,
    render_brief,
)
from dispatch_review.reliability.decompose import decompose  # noqa: E402

BLUE, ORANGE, GRAY, INK, INK2 = "#257de0", "#f47230", "#9c9c9c", "#191919", "#666666"
GOOD, BAD = "#1b64be", "#c42b2c"
DIVERGING = [[0.0, "#1757ac"], [0.5, "#efefef"], [1.0, "#c42b2c"]]
BAND_ORDER = [f"{d}_{p}" for d in ("weekday", "weekend") for p in C.DAYPARTS]
PROVIDER = C.PROVIDERS


def rdir() -> Path:
    env = os.environ.get("DR_RELIABILITY_DIR")
    return Path(env) if env else ROOT / "reports" / "results" / "reliability"


@st.cache_data(show_spinner=False)
def load_json() -> dict | None:
    p = rdir() / "reliability.json"
    return json.loads(p.read_text()) if p.exists() else None


@st.cache_data(show_spinner=False)
def load(name: str) -> pd.DataFrame:
    df = pd.read_parquet(rdir() / f"{name}.parquet")
    for c in ("period", "week", "day"):
        if c in df.columns:
            df[c] = pd.to_datetime(df[c])
    return df


def style(fig, height=300, legend=True):
    fig.update_layout(height=height, margin=dict(l=8, r=8, t=64 if legend else 40, b=8),
                      plot_bgcolor="white", paper_bgcolor="white", font=dict(color=INK, size=13),
                      title=dict(x=0, xanchor="left", font=dict(size=15)), showlegend=legend,
                      legend=dict(orientation="h", y=1.0, yanchor="bottom", x=0, title=None),
                      hoverlabel=dict(bgcolor="white", font_color=INK))
    fig.update_xaxes(showgrid=False, linecolor="#d9d9d9", tickfont=dict(color=INK2), automargin=True)
    fig.update_yaxes(gridcolor="#efefef", zeroline=False, tickfont=dict(color=INK2), automargin=True)
    return fig


def pp(x, d=1, sign=True):
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "n/a"
    return f"{100 * x:{'+' if sign else ''}.{d}f} pts"


def pct(x, d=1):
    return "n/a" if x is None or pd.isna(x) else f"{100 * x:.{d}f}%"


def method_name(m: str) -> str:
    """Readable name for a replay method, e.g. challenger(z=1.28,abstain=False,shrink=True)."""
    if m == "oracle":
        return "best possible five (hindsight)"
    if m == "random":
        return "random five"
    if m.startswith("challenger("):
        kv = dict(part.split("=") for part in m[len("challenger("):-1].split(","))
        bits = [f"z {kv.get('z')}"]
        if kv.get("shrink") == "True":
            bits.append("shrunk")
        if kv.get("abstain") == "True":
            bits.append("may skip")
        return f"mix-adjusted ({', '.join(bits)})"
    return label(m)


def holdout_table(rows) -> None:
    """The replay's per-method summary with readable names, whole ride counts and percentages."""
    t = pd.DataFrame(rows).copy()
    t["method"] = t["method"].map(method_name)
    for c_ in ("covered", "precision", "turnover", "capture"):
        if c_ in t:
            t[c_] = 100 * t[c_]
    t = t.rename(columns={"captured": "extra late rides caught", "oracle": "best possible",
                          "covered": "share of all extra late rides (%)", "precision": "picks that were material (%)",
                          "wasted": "picks not material", "unused": "reviews left unused",
                          "turnover": "week-to-week turnover (%)", "capture": "capture vs best (%)"})
    t = t.sort_values("capture vs best (%)", ascending=False)
    fmt = {"extra late rides caught": "%.0f", "best possible": "%.0f", "share of all extra late rides (%)": "%.1f",
           "picks that were material (%)": "%.1f", "week-to-week turnover (%)": "%.1f", "capture vs best (%)": "%.1f"}
    st.dataframe(t, hide_index=True, width="stretch",
                 column_config={k: st.column_config.NumberColumn(format=v) for k, v in fmt.items() if k in t})


def missing() -> bool:
    if load_json() is None:
        st.title("Late pickups")
        st.error("No late-pickup results yet. Run `python -m dispatch_review.cli report` "
                 "(or `python -m dispatch_review.reliability.run`).")
        return True
    return False


# ------------------------------------------------------------------------------------------------
def waterfall(d: dict, title: str):
    labels = ["Baseline", "Ride mix", "Comparable hours", "Unmatched cells", "This period"]
    vals = [d["share0"], d["mix"], d["within"], d["residual"], d["share1"]]
    fig = go.Figure(go.Waterfall(
        x=labels, y=[100 * v for v in vals], measure=["absolute", "relative", "relative", "relative", "total"],
        increasing=dict(marker_color=BAD), decreasing=dict(marker_color=GOOD),
        totals=dict(marker_color=GRAY), connector=dict(line=dict(color="#d9d9d9")),
        text=[f"{100 * vals[0]:.1f}%", f"{100 * vals[1]:+.1f}", f"{100 * vals[2]:+.1f}", f"{100 * vals[3]:+.1f}",
              f"{100 * vals[4]:.1f}%"], textposition="outside",
        hovertemplate="%{x}: %{y:.2f}<extra></extra>"))
    fig.update_layout(title=title, yaxis_title="late share (%)")
    return style(fig, 320, legend=False)


def page_monday():
    if missing():
        return
    R = load_json()
    days = load("city_days")
    cand = load("weekly_candidates")
    sundays = days[days["day"].dt.day_of_week == 6].sort_values("day")
    choice = st.selectbox("Monday morning", [d + pd.Timedelta(days=1) for d in sundays["day"]][::-1],
                          format_func=lambda d: f"{d:%A %d %B %Y}")
    y = sundays[sundays["day"] == choice - pd.Timedelta(days=1)].iloc[0]
    st.title("8 AM Monday: late pickups")
    st.caption("Late pickup = more than 10 minutes from request to pickup (a hypothetical operating rule). "
               "Pickup-hour cohort, known zones, NYC TLC High Volume FHV records. A historical replay, not a live feed.")
    c = st.columns(4)
    c[0].metric("Yesterday's late share", pct(y["share1"]), f"{100 * y['raw_change']:+.1f} pts vs 8 prior Sundays",
                delta_color="inverse")
    c[1].metric("From ride mix", pp(y["mix"]))
    c[2].metric("From comparable hours", pp(y["within"]))
    c[3].metric("Rides yesterday", f"{int(y['n1']):,}")
    v = challenge.verdict(100 * y["raw_change"], 100 * y["within"], 100 * y["within"])
    if v["class"] == "no alert":
        st.info(f"No city-wide alert: the late share moved {100 * y['raw_change']:+.1f} points, under the "
                f"{challenge.ALERT_MIN_RISE_PP:.0f}-point alert line.")
    else:
        st.warning(f"City-wide: {v['why']}")

    week = choice - pd.Timedelta(days=7)
    st.subheader(f"This week's five (week of {week:%d %b})")
    chosen = recommended(R["replay"])
    zs = picks_for(chosen, cand, week)
    p = pd.DataFrame({"rank": range(1, len(zs) + 1), "zone": zs})
    cw = cand[(cand["week"] == week)].set_index("zone")
    if p.empty:
        st.success("The ranking assigned no investigation this week: no zone cleared the 1-point lower bound.")
    else:
        rows = []
        for r in p.itertuples():
            z = cw.loc[r.zone]
            lo = (z["excess_late"] - 1.28 * z["excess_se"]) / z["n1"]
            rows.append({"rank": r.rank, "zone": z["zone_name"], "borough": z["borough"],
                         "rides": int(z["n1"]), "late share": 100 * z["share1"],
                         "raw change (pts)": 100 * z["raw_change"], "mix (pts)": 100 * z["mix"],
                         "comparable hours (pts)": 100 * z["within"],
                         "extra late rides": round(float(z["excess_late"])),
                         "action": challenge.verdict(100 * z["raw_change"], 100 * z["within"], 100 * lo)["action"]})
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                     column_config={k: st.column_config.NumberColumn(format="%.1f") for k in
                                    ["late share", "raw change (pts)", "mix (pts)", "comparable hours (pts)"]}
                     | {"extra late rides": st.column_config.NumberColumn(format="localized"),
                        "rides": st.column_config.NumberColumn(format="localized")})
    st.caption(f"Ranking: {label(chosen)}, the one the locked holdout supports (see Replay). The split columns "
               "check each pick. Open Challenge this alert to test any of them.")
    t = days.copy()
    t["share"] = 100 * t["share1"]
    fig = go.Figure(go.Scatter(x=t["day"], y=t["share"], mode="lines", line=dict(color=BLUE, width=2),
                               name="Late share", hovertemplate="%{x|%a %d %b}: %{y:.1f}%<extra></extra>"))
    fig.add_trace(go.Scatter(x=[y["day"]], y=[100 * y["share1"]], mode="markers", name="Yesterday",
                             marker=dict(size=10, color=BLUE, line=dict(color="white", width=2)), hoverinfo="skip"))
    fig.update_layout(title="City late share by pickup day (%)")
    st.plotly_chart(style(fig, legend=False), width="stretch")


# ------------------------------------------------------------------------------------------------
TEACHING = pd.DataFrame([("fast hours", 90, 9, 10, 1), ("slow hours", 10, 5, 90, 45)],
                        columns=["cell", "n0", "late0", "n1", "late1"])


def page_challenge():
    if missing():
        return
    R = load_json()
    cand = load("weekly_candidates")
    wk = load("weekly_cells")
    st.title("Challenge this alert")
    s = R["challenge_zone_weeks"]
    options = {}
    for r in s["top_reversals"][:5]:
        options[f"Reversal: {r['zone_name']}, week of {pd.Timestamp(r['week']):%d %b %Y}"] = (int(r["zone"]), pd.Timestamp(r["week"]))
    if s["strongest_attenuation"]:
        r = s["strongest_attenuation"][0]
        options[f"Attenuation: {r['zone_name']}, week of {pd.Timestamp(r['week']):%d %b %Y}"] = (int(r["zone"]), pd.Timestamp(r["week"]))
    options["Synthetic teaching case (not NYC data)"] = None
    options["Pick any zone and week"] = "any"
    label = st.selectbox("Alert", list(options))
    target = options[label]
    if target == "any":
        a, b = st.columns(2)
        week = a.selectbox("Week", sorted(cand["week"].unique())[::-1], format_func=lambda w: f"{pd.Timestamp(w):%d %b %Y}")
        zl = cand[cand["week"] == week].sort_values("zone_name")
        zone = b.selectbox("Zone", zl["zone"], format_func=lambda z: zl.set_index("zone").loc[z, "zone_name"])
        target = (int(zone), pd.Timestamp(week))
    if target is None:
        d = decompose(TEACHING).as_dict()
        st.caption("Synthetic: 100 rides each week. Every hour keeps the same late rate; rides move to slow hours.")
        cells = TEACHING.assign(band=TEACHING["cell"], provider="all")
        zname, trend = "Teaching case", None
    else:
        zone, week = target
        det = challenge.zone_detail(wk, zone, week)
        d, cells, trend = det["decomposition"], det["cells"], det["trend"]
        zname = cand.loc[cand["zone"] == zone, "zone_name"].iloc[0]
        if target is not None and "Reversal" in label or "Attenuation" in label:
            st.caption(f"Exploratory: the strongest case found among {s['alerts_searched']:,} alerts "
                       f"(zone-weeks whose raw late share rose 2+ points), searched with rules fixed in advance. "
                       "Picking the most striking case out of many is a search, not a test.")
    st.subheader(f"{zname}: late share {pct(d['share0'])} to {pct(d['share1'])} ({pp(d['raw_change'])})")
    hold = st.toggle("Hold the ride mix constant", value=False)
    if not hold:
        st.metric("Raw change in late share", pp(d["raw_change"]))
        st.caption("This is what a raw dashboard shows. Turn on the switch to compare like with like.")
    else:
        c = st.columns(3)
        c[0].metric("Raw change", pp(d["raw_change"]))
        c[1].metric("Comparable hours and providers", pp(d["within"]))
        c[2].metric("Explained by ride mix", pp(d["mix"]))
        se = None
        if target is not None:
            row = cand[(cand["zone"] == target[0]) & (cand["week"] == target[1])].iloc[0]
            se = row["excess_se"] / row["n1"]
        lower = d["within"] - 1.28 * se if se is not None else d["within"]
        v = challenge.verdict(100 * d["raw_change"], 100 * d["within"], 100 * lower)
        (st.error if v["action"] == "Investigate" else st.success if v["action"] == "Hold" else st.info)(
            f"**{v['action']}.** {v['why']}")
        st.plotly_chart(waterfall(d, "Where the change comes from (points)"), width="stretch")
        if d.get("residual") and abs(d["residual"]) > 0.001:
            st.caption(f"{pp(d['residual'])} sits in cells with rides in only one period (no rate to compare).")
        left, right = st.columns(2)
        with left:
            h = cells.copy()
            h["rate change (pts)"] = 100 * (h["late1"] / h["n1"].where(h["n1"] >= (1 if target is None else C.SUPPRESS_BELOW))
                                            - h["late0"] / h["n0"].where(h["n0"] >= (1 if target is None else C.SUPPRESS_BELOW)))
            piv = h.pivot_table(index="band", columns="provider", values="rate change (pts)", aggfunc="first")
            piv.columns = [PROVIDER.get(c_, c_) for c_ in piv.columns]
            fig = go.Figure(go.Heatmap(z=piv.values, x=list(piv.columns), y=[b.replace("_", " ") for b in piv.index],
                                       colorscale=DIVERGING, zmid=0, colorbar=dict(title="pts"),
                                       hovertemplate="%{y}, %{x}: %{z:+.1f} pts<extra></extra>"))
            fig.update_layout(title="Late-rate change by time band and provider")
            st.plotly_chart(style(fig, 360, legend=False), width="stretch")
        with right:
            h = cells.copy()
            h["share before"] = 100 * h["n0"] / h["n0"].sum()
            h["share now"] = 100 * h["n1"] / h["n1"].sum()
            h["cell"] = h["band"].str.replace("_", " ") + " " + h["provider"].map(lambda p: PROVIDER.get(p, p))
            h = h.sort_values("share now", ascending=True).tail(12)
            fig = go.Figure([go.Bar(y=h["cell"], x=h["share before"], orientation="h", name="Baseline", marker_color=GRAY),
                             go.Bar(y=h["cell"], x=h["share now"], orientation="h", name="This week", marker_color=BLUE)])
            fig.update_layout(title="Share of rides by cell (%)", barmode="group", bargap=0.25)
            st.plotly_chart(style(fig, 360), width="stretch")
        if trend is not None:
            fig = go.Figure(go.Scatter(x=trend["period"], y=100 * trend["share"], mode="lines+markers",
                                       line=dict(color=BLUE, width=2), name="Late share",
                                       hovertemplate="week of %{x|%d %b}: %{y:.1f}%<extra></extra>"))
            fig.update_layout(title="Weekly late share, this week and the 8 before (%)")
            st.plotly_chart(style(fig, 260, legend=False), width="stretch")
            row = cand[(cand["zone"] == target[0]) & (cand["week"] == target[1])].iloc[0]
            st.caption(f"Source quality: {int(row['n1']):,} included rides this week, {int(row['n0']):,} in the "
                       f"baseline; {int(row['n_common_cells'])} of {int(row['n_cells'])} cells have rides in both. "
                       "See Data trust for exclusions by month.")


# ------------------------------------------------------------------------------------------------
def page_replay():
    if missing():
        return
    R = load_json()["replay"]
    weeks_ = load("replay_weeks")
    picks = load("replay_picks")
    st.title("Replay: would the Monday five have been right?")
    st.caption("Each decision uses only data up to that week. The outcome is the next week's late pickups above "
               "reference rates frozen at decision time.")
    names = load("weekly_candidates")[["zone", "zone_name"]].drop_duplicates("zone").set_index("zone")["zone_name"]
    rec = recommended(R)
    methods = sorted(picks["method"].unique(), key=lambda m: (m != rec, m))
    a, b = st.columns([2, 3])
    method = a.selectbox("Method", methods, format_func=lambda m: method_name(m) + (" (recommended)" if m == rec else ""))
    ws = sorted(picks["week"].unique())
    week = b.select_slider("As of week", options=ws, value=ws[-1], format_func=lambda w: f"{pd.Timestamp(w):%d %b %Y}")
    hold_start = pd.Timestamp(R["weeks"]["holdout"][0])
    st.caption("Holdout week (locked until the method was frozen)." if pd.Timestamp(week) >= hold_start else "Development week.")
    p = picks[(picks["week"] == week) & (picks["method"] == method) & (picks["k"] == C.REVIEWS_PER_WEEK)].copy()
    p["zone"] = p["zone"].map(lambda z: names.get(z, str(z)))
    key = f"reveal-{method}-{week}"
    st.dataframe(p[["rank", "zone", "borough"]], hide_index=True, width="stretch")
    if st.button("Reveal next week", key="btn-" + key):
        st.session_state[key] = True
    if st.session_state.get(key):
        st.dataframe(p[["rank", "zone", "next_excess", "material"]].rename(
            columns={"next_excess": "extra late rides next week", "material": "material"}), hide_index=True, width="stretch",
            column_config={"extra late rides next week": st.column_config.NumberColumn(format="%.0f")})
        w = weeks_[(weeks_["week"] == week) & (weeks_["method"] == method) & (weeks_["k"] == C.REVIEWS_PER_WEEK)].iloc[0]
        st.metric("Captured vs the best possible five", pct(w["capture"]))
    st.subheader("Holdout summary (final 12 weeks, five reviews)")
    holdout_table(R["holdout"])
    st.caption(f"Strongest credible baseline on the holdout: {method_name(R['strongest_credible_baseline_on_holdout'])}. "
               f"Challenger / strongest baseline: {R['holdout_ratio_challenger_vs_strongest']:.2f}x. "
               f"Best possible five / strongest baseline: {R['ceiling']['holdout_oracle_over_strongest_baseline']:.2f}x.")


# ------------------------------------------------------------------------------------------------
def page_trust():
    if missing():
        return
    R = load_json()
    st.title("Data trust")
    t = R["reconciliation_total"]
    excluded = t["raw_records"] - t["included"]
    c = st.columns(3)
    c[0].metric("Raw records", f"{int(t['raw_records']):,}")
    c[1].metric("Included", f"{int(t['included']):,}")
    c[2].metric("Excluded", f"{int(excluded):,} ({100 * excluded / t['raw_records']:.2f}%)")
    steps = [("Duplicates", t["duplicate"]), ("No pickup time", t["missing_pickup"]),
             ("No request time", t["missing_request"]), ("Unknown zone", t["unknown_zone"]),
             ("Clock-change ambiguous", t["dst_ambiguous"]), ("Pickup before request", t["negative_wait"])]
    steps = sorted(steps, key=lambda s_: s_[1])
    fig = go.Figure(go.Bar(y=[s_[0] for s_ in steps], x=[s_[1] for s_ in steps], orientation="h", marker_color=ORANGE,
                           text=[f"{int(s_[1]):,}" for s_ in steps], textposition="outside", cliponaxis=False,
                           hovertemplate="%{y}: %{x:,} records<extra></extra>"))
    fig.update_layout(title="Records excluded, by reason (raw = included + these, every month)")
    fig.update_xaxes(showticklabels=False, range=[0, 1.2 * max(s_[1] for s_ in steps)])
    st.plotly_chart(style(fig, 300, legend=False), width="stretch")
    rec = pd.DataFrame(R["reconciliation"])
    st.dataframe(rec, hide_index=True, width="stretch",
                 column_config={c_: st.column_config.NumberColumn(format="localized")
                                for c_ in rec.columns if c_ != "source_month"})
    st.subheader("Sensitivity")
    sens = pd.DataFrame(R["sensitivity"])
    for c_ in ("late_share", "within_corr_with_primary", "top5_overlap_with_primary"):
        if c_ in sens:
            sens[c_] = sens[c_].round(3)
    st.dataframe(sens, hide_index=True, width="stretch",
                 column_config={c_: st.column_config.NumberColumn(format="localized") for c_ in ("rides", "late") if c_ in sens})
    st.subheader("Independent cross-check")
    st.json(R["sql_cross_check"])
    st.subheader("Approximation error of histogram percentiles")
    st.dataframe(pd.DataFrame(R["histogram_error"]).T, width="stretch")
    st.subheader("Pickup-hour vs request-hour cohort")
    g = pd.DataFrame(R["cohort_gap_by_hour"])
    fig = go.Figure([go.Scatter(x=g["hour"], y=100 * g["late_share_pickup_cohort"], name="by pickup hour", line=dict(color=BLUE)),
                     go.Scatter(x=g["hour"], y=100 * g["late_share_request_cohort"], name="by request hour", line=dict(color=ORANGE))])
    fig.update_layout(title="Late share by hour of day (%)")
    st.plotly_chart(style(fig, 280), width="stretch")


# ------------------------------------------------------------------------------------------------
def page_whatif():
    if missing():
        return
    R = load_json()["replay"]
    st.title("What-if: review capacity")
    st.caption("Uses the replay's measured hit rates. It counts reviews and material findings only; it assumes no "
               "benefit from a review, because the data cannot show what an investigation fixes.")
    by = R["holdout_by_capacity"]
    k = st.select_slider("Reviews per week", options=[int(x) for x in by], value=C.REVIEWS_PER_WEEK)
    minutes = st.number_input("Analyst hours per review", min_value=0.5, max_value=40.0, value=4.0, step=0.5)
    rows = pd.DataFrame(by[str(k)] if str(k) in by else by[k])
    method = recommended(R)
    r = rows.set_index("method").loc[method]
    assigned = k * r["weeks"] - r["unused"]
    c = st.columns(3)
    c[0].metric("Reviews assigned per week", f"{assigned / r['weeks']:.1f}")
    c[1].metric("Material findings per week", f"{(assigned - r['wasted']) / r['weeks']:.1f}")
    c[2].metric("Analyst hours per week", f"{minutes * assigned / r['weeks']:.0f}")
    st.caption(f"Ranking used: {method_name(method)}, the one the decision recommends.")
    holdout_table(rows.to_dict("records"))


def page_ask():
    if missing():
        return
    from dispatch_review.reliability.assistant import Assistant, Results

    st.title("Ask about the late-pickup review")
    st.caption("Answers come only from fixed functions over the saved results. Every number is checked against "
               "the evidence before it is shown, and each answer lists its sources.")
    examples = ["What should we investigate this week?", "Why is number 1 on the list?", "Did the ranking beat the simple baselines?",
                "Did any alert reverse once mix was held constant?", "How many records were excluded?", "What counts as late?"]
    pick = st.selectbox("Example questions", ["(type your own)"] + examples)
    q = st.text_input("Question", value="" if pick == "(type your own)" else pick)
    if q:
        ans = Assistant(Results(rdir())).ask(q)
        st.markdown(ans.text.replace("\n", "  \n"))
        st.caption(f"Route: {ans.route}. Numbers checked: {ans.checked_numbers}.")


def page_brief():
    if missing():
        return
    R = load_json()
    html = render_brief(R, load("weekly_candidates"), load("replay_picks"))
    st.title("Operations brief")
    st.download_button("Download the one-page brief (HTML)", html, file_name="ops-brief.html", mime="text/html")
    st.iframe(html, height=1100)


PAGES = {
    "monday": ("8 AM Monday", page_monday), "challenge": ("Challenge this alert", page_challenge),
    "replay": ("Replay", page_replay), "trust": ("Data trust", page_trust),
    "what-if": ("What-if capacity", page_whatif), "ask-review": ("Ask", page_ask), "brief": ("Operations brief", page_brief),
}

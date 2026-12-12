"""Draw the README figures from the saved results (reports/results/*.json).

    python scripts/figures.py [--results reports/results] [--out docs/figures]

Static PNGs so the README shows real results without a running app. Every value is read from
the JSON the analyses wrote; nothing is typed in.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib
import matplotlib.ticker

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
TEXT, TEXT2, GRID, SURFACE = "#191919", "#666666", "#e6e6e6", "#ffffff"
SERIES1, MUTED = "#257de0", "#b3b3b3"
PROD = "priority_score (production)"
LABELS = {
    "highest_wait": "Highest wait (naive)",
    "biggest_increase": "Biggest increase",
    "increase_z (no mix adjustment)": "Increase z-score",
    "excess_rider_minutes (no mix adjustment)": "Raw excess rider-minutes",
    "trailing_28d_z (all weekdays)": "Trailing 28-day z-score",
    "isolation_forest": "Isolation forest",
    "mix_adjusted_z": "Mix-adjusted z-score",
    "lightgbm_residual_z": "LightGBM residual z-score",
    PROD: "Priority score (production)",
}


def _style(ax):
    ax.set_facecolor(SURFACE)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(colors=TEXT2, labelsize=9, length=0)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def _hbar(rows, value, ci, title, xlabel, path, pct):
    rows = sorted(rows, key=lambda r: r[value])
    fig, ax = plt.subplots(figsize=(8, 4.2), dpi=150)
    fig.patch.set_facecolor(SURFACE)
    _style(ax)
    y = range(len(rows))
    colors = [SERIES1 if r["method"] == PROD else MUTED for r in rows]
    vals = [r[value] * (100 if pct else 1) for r in rows]
    ax.barh(list(y), vals, color=colors, height=0.6, edgecolor=SURFACE, linewidth=2)
    for i, r in enumerate(rows):
        lo, hi = (v * (100 if pct else 1) for v in r[ci])
        ax.plot([lo, hi], [i, i], color=TEXT2, linewidth=1)
        ax.text(hi + max(vals) * 0.015, i, f"{vals[i]:,.1f}%" if pct else f"{vals[i]:,.0f}",
                va="center", fontsize=9, color=TEXT)
    ax.set_yticks(list(y), [LABELS.get(r["method"], r["method"]) for r in rows], color=TEXT)
    ax.set_xlabel(xlabel, color=TEXT2, fontsize=9)
    ax.set_title(title, loc="left", color=TEXT, fontsize=11, pad=10)
    ax.set_xlim(0, max(v * (100 if pct else 1) for r in rows for v in r[ci]) * 1.15)
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}"))
    fig.tight_layout()
    fig.savefig(path, facecolor=SURFACE)
    plt.close(fig)


def monthly(explore, path):
    rows = explore["monthly"]
    months = [r["month"][:7] for r in rows]
    vals = [r["mean_wait_min"] for r in rows]
    fig, ax = plt.subplots(figsize=(8, 3.4), dpi=150)
    fig.patch.set_facecolor(SURFACE)
    _style(ax)
    ax.grid(axis="x", visible=False)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.plot(months, vals, color=SERIES1, linewidth=2, marker="o", markersize=5,
            markeredgecolor=SURFACE, markeredgewidth=1.5)
    for i in (0, vals.index(max(vals)), len(vals) - 1):
        ax.annotate(f"{vals[i]:.2f}", (months[i], vals[i]), textcoords="offset points", xytext=(0, 8),
                    ha="center", fontsize=9, color=TEXT)
    ax.set_ylim(0, max(vals) * 1.2)
    ax.set_ylabel("Mean wait, request to pickup (min)", color=TEXT2, fontsize=9)
    ax.set_title("Citywide mean wait by month, Nov 2025 to Oct 2026", loc="left", color=TEXT, fontsize=11, pad=10)
    plt.setp(ax.get_xticklabels(), rotation=0, fontsize=8)
    fig.tight_layout()
    fig.savefig(path, facecolor=SURFACE)
    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", type=Path, default=ROOT / "reports" / "results")
    ap.add_argument("--out", type=Path, default=ROOT / "docs" / "figures")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    explore = json.loads((a.results / "explore.json").read_text())
    exp = json.loads((a.results / "experiments.json").read_text())
    if exp.get("synthetic"):
        raise SystemExit("results are from the synthetic fixture; figures are only drawn from real data")
    monthly(explore, a.out / "monthly_wait.png")
    _hbar(exp["injection"]["test"], "problem_recall_at_5", "problem_recall_ci95",
          "Planted problems found in the daily top five (test window, 5 seeds)",
          "Recall@5, with 95% interval from resampling whole dates", a.out / "detection_recall.png", pct=True)
    lists = [dict(method=k, **v) for k, v in exp["scenarios"]["lists"].items()]
    _hbar(lists, "excess_rider_minutes_per_day", "excess_rider_minutes_per_day_ci95",
          "Excess rider-minutes a day covered by each top-five list (test window)",
          "Rider-minutes of performance-driven excess wait per day, with 95% interval",
          a.out / "rider_minutes.png", pct=False)
    print(f"wrote figures to {a.out}")


if __name__ == "__main__":
    main()

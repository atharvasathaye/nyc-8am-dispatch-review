"""Two README figures for the late-pickup analysis, drawn from reliability.json only.

    python scripts/reliability_figures.py [--results reports/results/reliability] [--out docs/figures]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

TEXT, TEXT2, GRID = "#191919", "#666666", "#e6e6e6"
BLUE, GRAY = "#257de0", "#b3b3b3"
NAMES = {"oracle": "Best possible (hindsight)", "highest_volume": "Highest ride volume",
         "last_week_excess": "Last week's extra late rides", "largest_raw_jump": "Largest raw jump",
         "highest_late_share": "Highest late share", "random": "Random five"}


def _axes(ax):
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(colors=TEXT2, length=0)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def replay_chart(r: dict, out: Path) -> None:
    rep = r["replay"]
    hold = {x["method"]: x for x in rep["holdout"]}
    ch = rep["chosen_on_dev"]["challenger"]
    order = ["oracle", "highest_volume", ch, "last_week_excess", "largest_raw_jump", "highest_late_share", "random"]
    labels = [NAMES.get(m, "Mix-adjusted ranking") for m in order]
    vals = [100 * hold[m]["capture"] for m in order]
    fig, ax = plt.subplots(figsize=(8, 3.6), dpi=150)
    colors = [BLUE if m == ch else GRAY for m in order]
    bars = ax.barh(labels[::-1], vals[::-1], color=colors[::-1], height=0.6)
    for b, v in zip(bars, vals[::-1]):
        ax.text(v + 1, b.get_y() + b.get_height() / 2, f"{v:.0f}%", va="center", color=TEXT, fontsize=9)
    _axes(ax)
    ax.set_xlim(0, 112)
    ax.set_xlabel("Share of the best possible next-week extra late rides captured", color=TEXT2, fontsize=9)
    ax.set_title(f"Locked holdout, {rep['bootstrap_vs_strongest']['weeks']} weeks, five reviews a week",
                 color=TEXT, fontsize=11, loc="left")
    fig.tight_layout()
    fig.savefig(out / "replay_holdout.png")
    plt.close(fig)


def trend_chart(r: dict, out: Path) -> None:
    t = pd.DataFrame(r["city_trend"])
    t["week"] = pd.to_datetime(t["week"])
    fig, ax = plt.subplots(figsize=(8, 3.2), dpi=150)
    ax.plot(t["week"], 100 * t["late_share"], color=BLUE, linewidth=2)
    _axes(ax)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.grid(axis="x", visible=False)
    ax.set_ylabel("% of completed rides", color=TEXT2, fontsize=9)
    ax.set_title("Weekly share of rides picked up more than 10 minutes after the request", color=TEXT,
                 fontsize=11, loc="left")
    fig.tight_layout()
    fig.savefig(out / "late_share_weekly.png")
    plt.close(fig)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="reports/results/reliability")
    ap.add_argument("--out", default="docs/figures")
    a = ap.parse_args(argv)
    r = json.loads((Path(a.results) / "reliability.json").read_text())
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    replay_chart(r, out)
    trend_chart(r, out)
    print(f"wrote {out}/replay_holdout.png and late_share_weekly.png")


if __name__ == "__main__":
    main()

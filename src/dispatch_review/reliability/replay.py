"""Rolling chronological replay of the Monday five.

Each decision week t uses only weeks up to t. Every method ranks the zones that meet the support
rule; the outcome is next week's (t+1) excess late pickups against reference rates frozen at t.

    captured@k      sum over the k picks of max(next_excess, 0)
    oracle@k        the same for the k eligible zones with the largest realised excess (hindsight)
    capture@k       captured / oracle
    covered         captured / total positive excess over all zones
    precision@k     picks that turned out material (>= MATERIAL_EXCESS_RIDES and >= MATERIAL_EFFECT_PP)
    wasted          picks that were not material
    turnover        share of picks not picked the week before

The last HOLDOUT_WEEKS evaluable weeks are a locked holdout: the challenger's settings and the
"frozen baseline" are chosen on the development weeks only, then both are scored once on it."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from . import contract as C
from .weekly import all_candidates, outcomes, weeks

BASELINES = ["highest_volume", "highest_late_share", "largest_raw_jump", "last_week_excess", "random"]


@dataclass(frozen=True)
class Challenger:
    z: float = 1.28            # one-sided lower bound multiplier on the shrunk effect
    abstain: bool = True       # assign fewer than k when too few zones clear the material effect
    shrink: bool = True

    @property
    def name(self) -> str:
        return f"challenger(z={self.z},abstain={self.abstain},shrink={self.shrink})"


GRID = [Challenger(z, a, s) for z in (0.0, 1.28) for a in (True, False) for s in (True, False)]


def _shrink_factor(c: pd.DataFrame) -> pd.Series:
    """Empirical-Bayes factor tau^2 / (tau^2 + se^2) for the within effect (in rides per ride),
    with tau^2 from the spread of this week's estimates across eligible zones (method of moments).
    Uses only the decision week, so it cannot see the future."""
    se2 = (c["excess_se"] / c["n1"]) ** 2
    eff = c["excess_late"] / c["n1"]
    tau2 = max(float(eff.var(ddof=1) - se2.mean()), 1e-12)
    return tau2 / (tau2 + se2)


def scores(c: pd.DataFrame, method: str | Challenger, rng: np.random.Generator) -> pd.Series:
    """Higher is more urgent. NaN means the method declines to pick the zone."""
    if method == "highest_volume":
        return c["n1"]
    if method == "highest_late_share":
        return c["share1"]
    if method == "largest_raw_jump":
        return c["raw_change"]
    if method == "last_week_excess":
        return c["excess_late"]
    if method == "random":
        return pd.Series(rng.random(len(c)), index=c.index)
    if isinstance(method, Challenger):
        eff = c["excess_late"] / c["n1"]
        se = c["excess_se"] / c["n1"]
        k = _shrink_factor(c) if method.shrink else 1.0
        lower = eff * k - method.z * se * np.sqrt(k)
        s = lower * c["n1"]           # expected excess late rides next week at this week's volume
        if method.abstain:
            s = s.where(100 * lower >= C.MATERIAL_EFFECT_PP)
        return s
    raise ValueError(method)


def pick(c: pd.DataFrame, method, k: int, rng: np.random.Generator) -> list[int]:
    e = c[c["eligible"]].copy()
    e["score"] = scores(e, method, rng)
    e = e.dropna(subset=["score"]).sort_values(["score", "zone"], ascending=[False, True])
    return e["zone"].head(k).astype(int).tolist()


def run(cells: pd.DataFrame, zone_info: pd.DataFrame, methods: list, capacities=C.CAPACITIES,
        support=C.SUPPORT) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Returns (week-level metrics, every pick with its outcome)."""
    cand = all_candidates(cells, support)
    ws = weeks(cells)
    decision_weeks = [w for w in ws[C.WEEKLY_BASELINE_WEEKS:] if w + pd.Timedelta(days=7) in set(ws)]
    boro = zone_info.set_index("zone")["borough"]
    rows: list[dict] = []
    picks_out: list[dict] = []
    prev: dict[tuple, list] = {}
    for w in decision_weeks:
        c = cand[cand["week"] == w]
        o = outcomes(cells, w).set_index("zone")
        pos = o["next_excess"].clip(lower=0)
        elig = c.loc[c["eligible"], "zone"].astype(int)
        elig_pos = pos.reindex(elig).fillna(0).sort_values(ascending=False)
        material = (o["next_excess"] >= C.MATERIAL_EXCESS_RIDES) & (o["next_effect_pp"] >= C.MATERIAL_EFFECT_PP)
        for k in capacities:
            oracle = float(elig_pos.head(k).sum())
            for m in [*methods, "oracle"]:
                name = m.name if isinstance(m, Challenger) else m
                rng = np.random.default_rng([C.RANDOM_SEED, int(w.strftime("%Y%m%d")), k])
                p = elig_pos.head(k).index.tolist() if m == "oracle" else pick(c, m, k, rng)
                got = pos.reindex(p).fillna(0)
                mat = material.reindex(p).fillna(False)
                before = prev.get((name, k), [])
                rows.append({
                    "week": w, "k": k, "method": name, "n_picks": len(p),
                    "captured": float(got.sum()), "oracle": oracle,
                    "capture": float(got.sum()) / oracle if oracle > 0 else np.nan,
                    "covered": float(got.sum()) / float(pos.sum()) if pos.sum() > 0 else np.nan,
                    "precision": float(mat.mean()) if p else np.nan,
                    "wasted": int((~mat).sum()), "unused": k - len(p),
                    "turnover": (len(set(p) - set(before)) / len(p)) if (p and before) else np.nan,
                    "n_eligible": int(len(elig)), "total_pos_excess": float(pos.sum()),
                })
                prev[(name, k)] = p
                for rank, z in enumerate(p, 1):
                    picks_out.append({"week": w, "k": k, "method": name, "rank": rank, "zone": z,
                                      "borough": boro.get(z, "Unknown"),
                                      "next_excess": float(o["next_excess"].get(z, 0.0)),
                                      "material": bool(material.get(z, False))})
    return pd.DataFrame(rows), pd.DataFrame(picks_out)


def split(metrics: pd.DataFrame, holdout_weeks: int = C.HOLDOUT_WEEKS) -> tuple[list, list]:
    ws = sorted(metrics["week"].unique())
    return ws[:-holdout_weeks], ws[-holdout_weeks:]


def summarise(metrics: pd.DataFrame, weeks_: list, k: int) -> pd.DataFrame:
    m = metrics[(metrics["k"] == k) & (metrics["week"].isin(weeks_))]
    g = m.groupby("method")
    out = g.agg(captured=("captured", "sum"), oracle=("oracle", "sum"), covered=("covered", "mean"),
                precision=("precision", "mean"), wasted=("wasted", "sum"), unused=("unused", "sum"),
                turnover=("turnover", "mean"), weeks=("week", "nunique")).reset_index()
    out["capture"] = out["captured"] / out["oracle"]
    return out.sort_values("captured", ascending=False).reset_index(drop=True)


def paired_bootstrap(metrics: pd.DataFrame, weeks_: list, a: str, b: str, k: int = C.REVIEWS_PER_WEEK,
                     n_boot: int = 4000, seed: int = C.RANDOM_SEED) -> dict:
    """Week-level paired bootstrap of captured(a) / captured(b) and captured(a) - captured(b)."""
    m = metrics[(metrics["k"] == k) & (metrics["week"].isin(weeks_))]
    x = m[m["method"] == a].set_index("week")["captured"]
    y = m[m["method"] == b].set_index("week")["captured"].reindex(x.index)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(x), size=(n_boot, len(x)))
    xs, ys = x.to_numpy()[idx].sum(1), y.to_numpy()[idx].sum(1)
    ratio = xs / np.where(ys > 0, ys, np.nan)
    diff = (xs - ys) / len(x)
    return {"a": a, "b": b, "weeks": len(x),
            "ratio": float(x.sum() / y.sum()) if y.sum() > 0 else None,
            "ratio_ci90": [float(np.nanquantile(ratio, 0.05)), float(np.nanquantile(ratio, 0.95))],
            "diff_per_week": float((x - y).mean()),
            "diff_ci90": [float(np.quantile(diff, 0.05)), float(np.quantile(diff, 0.95))],
            "weeks_a_better": int((x > y).sum()), "weeks_b_better": int((x < y).sum())}


def choose_on_dev(metrics: pd.DataFrame, dev: list, k: int = C.REVIEWS_PER_WEEK) -> dict:
    s = summarise(metrics, dev, k).set_index("method")
    base = s.loc[[b for b in BASELINES if b in s.index and b != "random"]]   # random is a floor, not a policy
    chal = s.loc[[g.name for g in GRID if g.name in s.index]]
    return {"frozen_baseline": base["captured"].idxmax(), "challenger": chal["captured"].idxmax()}


def evaluate(cells: pd.DataFrame, zone_info: pd.DataFrame, out_dir: Path | None = None) -> dict:
    metrics, picks = run(cells, zone_info, [*BASELINES, *GRID])
    dev, hold = split(metrics)
    k = C.REVIEWS_PER_WEEK
    chosen = choose_on_dev(metrics, dev, k)
    dev_sum, hold_sum = summarise(metrics, dev, k), summarise(metrics, hold, k)
    # the "strongest credible baseline" is the best simple baseline on the holdout, with random excluded
    credible = hold_sum[hold_sum["method"].isin([b for b in BASELINES if b != "random"])]
    strongest = credible.sort_values("captured", ascending=False).iloc[0]["method"]
    hold_idx = hold_sum.set_index("method")
    dev_idx = dev_sum.set_index("method")
    res = {
        "weeks": {"decision_weeks": len(dev) + len(hold), "dev": [str(dev[0].date()), str(dev[-1].date())],
                  "holdout": [str(hold[0].date()), str(hold[-1].date())]},
        "chosen_on_dev": chosen,
        "ceiling": {
            "dev_oracle_over_best_baseline": float(dev_idx.loc["oracle", "captured"] /
                                                   dev_idx.loc[chosen["frozen_baseline"], "captured"]),
            "holdout_oracle_over_strongest_baseline": float(hold_idx.loc["oracle", "captured"] /
                                                            hold_idx.loc[strongest, "captured"]),
        },
        "strongest_credible_baseline_on_holdout": strongest,
        "holdout_ratio_challenger_vs_strongest": float(hold_idx.loc[chosen["challenger"], "captured"] /
                                                       hold_idx.loc[strongest, "captured"]),
        "holdout_ratio_challenger_vs_frozen": float(hold_idx.loc[chosen["challenger"], "captured"] /
                                                    hold_idx.loc[chosen["frozen_baseline"], "captured"]),
        "bootstrap_vs_strongest": paired_bootstrap(metrics, hold, chosen["challenger"], strongest, k),
        "bootstrap_vs_frozen": paired_bootstrap(metrics, hold, chosen["challenger"], chosen["frozen_baseline"], k),
        "dev": dev_sum.to_dict("records"), "holdout": hold_sum.to_dict("records"),
        "holdout_by_capacity": {kk: summarise(metrics, hold, kk).to_dict("records") for kk in C.CAPACITIES},
    }
    hp = picks[(picks["k"] == k) & (picks["week"].isin(hold))]
    res["holdout_by_borough"] = (hp.groupby(["method", "borough"]).agg(
        picks=("zone", "size"), material=("material", "sum"),
        captured=("next_excess", lambda s: float(s.clip(lower=0).sum()))).reset_index().to_dict("records"))
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        metrics.to_parquet(out_dir / "replay_weeks.parquet", index=False)
        picks.to_parquet(out_dir / "replay_picks.parquet", index=False)
        (out_dir / "replay.json").write_text(json.dumps(res, indent=2, default=str))
    return res

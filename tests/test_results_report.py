"""The results write-up for the earlier version: value formatting, each section on small hand-made
inputs, and the command that writes the file."""
from __future__ import annotations

import json

from dispatch_review import report


def test_number_formats():
    assert report._f(None) == "n/a" and report._f(float("nan")) == "n/a"
    assert report._f(-0.001) == "0.00"
    assert report._f(0.1234, 1, pct=True) == "12.3%"
    assert report._ci(None) == "" and report._ci([0.1, 0.2]) == "10.0% to 20.0%"


def test_cell_formats_by_column():
    c = report._cell
    assert c("x", None) == "n/a"
    assert c("is_airport", True) == "yes" and c("is_airport", False) == "no"
    assert c("month", "2026-03-01T00:00:00") == "2026-03"
    assert c("day", "2026-03-04T00:00:00") == "2026-03-04"
    assert c("daypart", "am_peak") == "am peak" and c("zone_name", "a_b") == "a_b"
    assert c("long_wait_share", 0.005) == "0.50%" and c("long_wait_share", 0.25) == "25.0%"
    assert c("requests_per_day", 1234.6) == "1,235"
    assert c("requests", 1500.0) == "1,500" and c("flags", 3) == "3"
    assert c("mean_wait_min", 4.256) == "4.26"


def _explore():
    return {
        "monthly": [{"month": "2026-03-01T00:00:00", "requests": 1000, "valid_share": 0.99,
                     "mean_wait_min": 4.2, "long_wait_share": 0.05}],
        "city_decomposition_monthly": [{"period": "2026-03-01T00:00:00", "mean_wait_min": 4.2,
                                        "change_vs_first_min": 0.0, "mix_effect_min": 0.1,
                                        "performance_effect_min": -0.1}],
        "daypart": [{"daypart": "am_peak", "requests": 10, "mean_wait_min": 5.0, "long_wait_share": 0.1}],
        "wav": [{"is_wav_request": True, "requests": 3, "mean_wait_min": 9.0, "long_wait_share": 0.3}],
        "weather_matched": [{"wet_minus_dry_wait_min": 0.4, "wet_demand_change_pct": 0.08, "matched_cells": 1200}],
    }


def test_explore_section():
    text = "\n".join(report.explore_section(_explore()))
    assert "**By month**" in text and "| 2026-03 | 1,000 | 99.0% |" in text
    assert "**By daypart**" in text and "am peak" in text
    assert "**Wheelchair-accessible requests**" in text and "| yes |" in text
    assert "wait difference 0.40 min" in text and "1,200 matched cells" in text
    assert "**By borough**" not in text   # absent keys are skipped
    assert report.explore_section({}) == ["## What the data shows", ""]


def test_agent_section():
    a = {"summary": {"provider": "offline", "n_cases": 4, "pass_rate": 0.75, "withheld": 1,
                     "verifier_mutations": {"detected": 9, "n": 10},
                     "by_category": {"lookup": {"passed": 2, "n": 2}, "refusal": "1/2"}}}
    text = "\n".join(report.agent_section(a))
    assert "Provider: offline. 4 cases." in text
    assert "| Pass rate | 75.0% |" in text and "| Answers withheld by the check | 1 |" in text
    assert "9 of 10" in text and "lookup 2/2, refusal 1/2" in text
    bare = "\n".join(report.agent_section({"cases": [1, 2]}))
    assert "Provider: offline. 2 cases." in bare


def _model(name, wmae):
    return {"model": name, "wmae_min": wmae, "coverage": 0.9}


def _experiments(best_wmae):
    base = "same_weekday_4wk (production baseline)"
    return {"expected_wait_models": {
        "split": {"test_start": "2026-01-01", "end": "2026-02-01"}, "n_cells": {"test": 500},
        "windows": {"test": {"noise_floor_wmae_min": 1.0,
                             "models": [_model(base, 2.0), _model("lightgbm", best_wmae)]}}}}


def test_models_section_floor_and_gap():
    at_floor = "\n".join(report.models_section(_experiments(1.01)))
    assert "at the sampling-noise floor" in at_floor and "not mathematically reachable" in at_floor
    gap = "\n".join(report.models_section(_experiments(1.5)))
    assert "closes 50% of the gap" in gap


def _inj(method, recall, decoy):
    return {"method": method, "problem_recall_at_5": recall, "decoy_rate_at_5": decoy}


def test_detection_factor_wording():
    def text(b, p):
        e = {"injection": {"test": [_inj("highest_wait", *b), _inj("priority_score (production)", *p)]}}
        return "\n".join(report.detection_section(e))
    assert "missed problems: no change" in text((0.5, 0.2), (0.5, 0.1))
    assert "missed problems: all removed" in text((0.5, 0.2), (1.0, 0.2))
    assert "(up from none)" in text((0.5, 0.0), (0.5, 0.1))
    assert "2.0x more" in text((0.5, 0.1), (0.5, 0.2))
    assert "is not the best ranker" in text((0.9, 0.0), (0.5, 0.0))


def test_scenarios_absent():
    assert report.scenario_section({}) == []


def test_main_writes_results(tmp_path, capsys):
    res = tmp_path / "results"
    res.mkdir()
    (res / "explore.json").write_text(json.dumps({**_explore(), "synthetic": True}))
    (res / "agent_eval.json").write_text(json.dumps({"summary": {"n_cases": 1, "pass_rate": 1.0}}))
    report.main(["--results", str(res)])
    text = (tmp_path / "results.md").read_text()
    assert "Synthetic test data" in text and "_experiments.json not found: section not run._" in text
    assert "## AI agent evaluation" in text
    assert "wrote" in capsys.readouterr().out

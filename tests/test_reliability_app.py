"""The late-pickup pages render on synthetic results, the toggles and the reveal button work,
and the replay page shows next-week outcomes only after the reveal."""
import json

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402
from test_app import APP_DIR  # noqa: E402

PAGES = ["monday", "challenge", "replay", "trust", "what-if", "ask-review", "brief"]


def _app(page, monkeypatch, out):
    monkeypatch.setenv("DR_RELIABILITY_DIR", str(out))
    script = f"import sys; sys.path.insert(0, {str(APP_DIR)!r}); import dashboard; dashboard.render({page!r})"
    at = AppTest.from_string(script, default_timeout=120)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


@pytest.mark.parametrize("page", PAGES)
def test_reliability_page_renders(reliability_fixture, page, monkeypatch):
    _app(page, monkeypatch, reliability_fixture["out"])


def test_challenge_every_option_and_toggle(reliability_fixture, monkeypatch):
    at = _app("challenge", monkeypatch, reliability_fixture["out"])
    options = at.selectbox[0].options
    assert any(o.startswith("Synthetic teaching case") for o in options)
    for o in options:
        at.selectbox[0].select(o).run()
        at.toggle[0].set_value(True).run()
        assert not at.exception, (o, [e.value for e in at.exception])
        assert any("Explained by ride mix" == m.label for m in at.metric)


def test_teaching_case_is_pure_mix(reliability_fixture, monkeypatch):
    at = _app("challenge", monkeypatch, reliability_fixture["out"])
    at.selectbox[0].select("Synthetic teaching case (not NYC data)").run()
    at.toggle[0].set_value(True).run()
    vals = {m.label: m.value for m in at.metric}
    assert vals["Raw change"] == "+32.0 pts"
    assert vals["Comparable hours and providers"] == "+0.0 pts"
    assert vals["Explained by ride mix"] == "+32.0 pts"


def test_replay_hides_outcome_until_reveal(reliability_fixture, monkeypatch):
    at = _app("replay", monkeypatch, reliability_fixture["out"])
    cols_before = [list(df.value.columns) for df in at.dataframe]
    assert not any("extra late rides next week" in c for c in cols_before)
    at.button[0].click().run()
    cols_after = [list(df.value.columns) for df in at.dataframe]
    assert any("extra late rides next week" in c for c in cols_after)


def test_monday_never_uses_future_weeks(reliability_fixture):
    """The candidates for week t are built only from weeks up to t: corrupting later weeks of the
    synthetic cells leaves week t's numbers unchanged."""
    import pandas as pd

    from dispatch_review.reliability.weekly import candidates

    wk = pd.read_parquet(reliability_fixture["out"] / "weekly_cells.parquet")
    wk["period"] = pd.to_datetime(wk["period"])
    weeks = sorted(wk["period"].unique())
    t = weeks[10]
    a = candidates(wk, t, (200, 800)).set_index("zone")
    bad = wk.copy()
    bad.loc[bad["period"] > t, "late"] = bad.loc[bad["period"] > t, "n"]
    b = candidates(bad, t, (200, 800)).set_index("zone")
    pd.testing.assert_frame_equal(a.sort_index(), b.sort_index())


def test_results_have_cross_check_and_holdout(reliability_fixture):
    R = json.loads((reliability_fixture["out"] / "reliability.json").read_text())
    x = R["sql_cross_check"]
    assert x["rows_compared"] == x["rows_pandas"] > 0
    assert max(x["max_abs_diff_raw_change"], x["max_abs_diff_mix"], x["max_abs_diff_within"]) < 1e-9
    rep = R["replay"]
    assert len(rep["weeks"]["holdout"]) == 2
    names = {r["method"] for r in rep["holdout"]}
    assert {"oracle", "highest_volume", "random", rep["chosen_on_dev"]["challenger"]} <= names
    t = R["reconciliation_total"]
    parts = ["duplicate", "missing_pickup", "missing_request", "unknown_zone", "dst_ambiguous", "negative_wait", "included"]
    assert sum(t[p] for p in parts) == t["raw_records"]



def test_method_names_are_readable():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
    import reliability_pages as rp

    assert rp.method_name("oracle") == "best possible five (hindsight)"
    assert rp.method_name("last_week_excess") == "last week's extra late rides"
    assert rp.method_name("challenger(z=1.28,abstain=True,shrink=True)") == "mix-adjusted (z 1.28, shrunk, may skip)"

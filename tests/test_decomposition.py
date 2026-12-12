"""Decomposition fixtures from the brief, each checked by both implementations."""
from __future__ import annotations

import math

import pandas as pd
import pytest

from dispatch_review.reliability.decompose import (
    decompose,
    decompose_plain,
    within_standard_error,
)


def cells(rows):
    return pd.DataFrame(rows, columns=["cell", "n0", "late0", "n1", "late1"])


def both(df):
    d = decompose(df)
    p = decompose_plain(list(df[["n0", "late0", "n1", "late1"]].itertuples(index=False, name=None)))
    for k in ("raw_change", "mix", "within", "residual"):
        assert math.isclose(getattr(d, k), p[k], abs_tol=1e-12), k
    return d


def test_pure_mix_shift_14_to_46_percent():
    # baseline 90 rides at 10% late + 10 at 50%; current 10 at 10% + 90 at 50%
    d = both(cells([("fast", 90, 9, 10, 1), ("slow", 10, 5, 90, 45)]))
    assert d.share0 == pytest.approx(0.14) and d.share1 == pytest.approx(0.46)
    assert d.mix == pytest.approx(0.32) and d.within == pytest.approx(0.0, abs=1e-15)
    assert d.residual == pytest.approx(0.0, abs=1e-15)


def test_pure_deterioration_same_mix():
    d = both(cells([("a", 100, 10, 100, 20), ("b", 100, 30, 100, 40)]))
    assert d.mix == pytest.approx(0.0, abs=1e-15) and d.within == pytest.approx(0.10)


def test_mixed_case_adds_up_exactly():
    d = both(cells([("a", 300, 30, 200, 30), ("b", 100, 40, 250, 120), ("c", 50, 5, 50, 4)]))
    assert d.raw_change == pytest.approx(d.mix + d.within, abs=1e-12)
    assert d.mix > 0 and d.within > 0


def test_sparse_cells_still_exact_and_wide_error():
    d = both(cells([("a", 3, 1, 2, 2), ("b", 400, 40, 410, 42)]))
    assert d.raw_change == pytest.approx(d.mix + d.within, abs=1e-12)
    se_sparse = within_standard_error(cells([("a", 3, 1, 2, 2)]))
    se_dense = within_standard_error(cells([("b", 400, 40, 410, 42)]))
    assert se_sparse > 10 * se_dense


def test_new_provider_goes_to_residual():
    # a provider that only exists in the current period has no baseline rate
    d = both(cells([("uber", 100, 10, 100, 10), ("new", 0, 0, 100, 50)]))
    assert d.share1 == pytest.approx(0.30) and d.raw_change == pytest.approx(0.20)
    assert d.mix == pytest.approx(0.0, abs=1e-15) and d.within == pytest.approx(0.0, abs=1e-15)
    assert d.residual == pytest.approx(0.20)
    assert d.common_share1 == pytest.approx(0.5) and d.n_common_cells == 1


def test_within_std_matches_within_when_mix_is_stable():
    d = both(cells([("a", 100, 10, 100, 15), ("b", 50, 10, 50, 20)]))
    assert d.within_std == pytest.approx(d.within)


def test_reversal_raw_up_within_down():
    # Simpson-style: every cell improves, the city looks worse because rides moved to slow cells
    d = both(cells([("fast", 900, 90, 200, 16), ("slow", 100, 50, 800, 360)]))
    assert d.raw_change > 0.2 and d.within < 0 and d.mix > d.raw_change

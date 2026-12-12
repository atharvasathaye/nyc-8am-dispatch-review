"""The claims ledger matches the published results, and the README's headline numbers are in it."""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "reports" / "results" / "reliability"


def test_claims_ledger_is_current(tmp_path):
    if not (RESULTS / "reliability.json").exists():
        import pytest
        pytest.skip("no published results")
    out = tmp_path / "claims.md"
    subprocess.check_call([sys.executable, str(ROOT / "scripts" / "claims_ledger.py"), "--results", str(RESULTS),
                           "--out", str(out)])
    assert out.read_text() == (ROOT / "docs" / "claims.md").read_text()


def test_readme_headline_numbers_are_claims():
    if not (RESULTS / "reliability.json").exists():
        import pytest
        pytest.skip("no published results")
    claims = (ROOT / "docs" / "claims.md").read_text()
    head = (ROOT / "README.md").read_text().split("## Earlier version")[0]
    r = json.loads((RESULTS / "reliability.json").read_text())
    for num in re.findall(r"\d+\.\d+x|\d{1,3}(?:,\d{3})+", head):
        assert num.rstrip("x") in claims or num in claims, f"README number {num} is not in docs/claims.md"
    assert r["replay"]["bootstrap_vs_strongest"]["weeks"] == 12

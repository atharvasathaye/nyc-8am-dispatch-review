"""Every column a report or analyst can see is documented in the data dictionary."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_data_dictionary_covers_marts_and_reporting(built_fixture, tmp_path):
    spec = importlib.util.spec_from_file_location("data_dictionary", ROOT / "scripts" / "data_dictionary.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    wh = str(built_fixture["warehouse"])
    assert mod.main(["--warehouse", wh, "--check"]) == 0
    out = tmp_path / "dd.md"
    assert mod.main(["--warehouse", wh, "--out", str(out)]) == 0
    text = out.read_text()
    assert "## reporting.rpt_daily_priorities" in text and "| `priority_score` |" in text

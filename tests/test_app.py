"""Every dashboard page renders on the synthetic fixture without raising."""
import os
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

APP_DIR = Path(__file__).resolve().parents[1] / "app"
PAGES = ["overview", "priorities", "root-cause", "geography", "trends", "ask", "briefing", "methods"]


@pytest.mark.parametrize("page", PAGES)
def test_page_renders(built_fixture, page, monkeypatch):
    monkeypatch.setenv("DR_WAREHOUSE", str(built_fixture["warehouse"]))
    script = f"import sys; sys.path.insert(0, {str(APP_DIR)!r}); import dashboard; dashboard.render({page!r})"
    at = AppTest.from_string(script, default_timeout=120)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert os.environ["DR_WAREHOUSE"] == str(built_fixture["warehouse"])

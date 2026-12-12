"""Every dashboard page renders on the synthetic fixture without raising."""
import shutil
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

APP_DIR = Path(__file__).resolve().parents[1] / "app"
PAGES = ["overview", "priorities", "root-cause", "geography", "trends", "ask", "briefing", "methods"]


@pytest.fixture(scope="module")
def app_warehouse(built_fixture, tmp_path_factory):
    """A private copy of the fixture warehouse. The app caches a locked, external-access-off
    connection for the life of the process, and DuckDB refuses a second connection to the same
    file with different settings, so sharing the file would break later tests (it did)."""
    dst = tmp_path_factory.mktemp("app") / "dispatch.duckdb"
    shutil.copy(built_fixture["warehouse"], dst)
    return dst


@pytest.mark.parametrize("page", PAGES)
def test_page_renders(app_warehouse, page, monkeypatch):
    monkeypatch.setenv("DR_WAREHOUSE", str(app_warehouse))
    script = f"import sys; sys.path.insert(0, {str(APP_DIR)!r}); import dashboard; dashboard.render({page!r})"
    at = AppTest.from_string(script, default_timeout=120)
    at.run()
    assert not at.exception, [e.value for e in at.exception]

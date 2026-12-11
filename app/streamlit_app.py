"""The 8 AM Dispatch Review: Streamlit app.

    streamlit run app/streamlit_app.py

Reads the DuckDB warehouse built by `python -m dispatch_review.pipeline build` (path from
DR_WAREHOUSE, default data/warehouse/dispatch.duckdb) and the result files in reports/results.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from dashboard import main  # noqa: E402

main()

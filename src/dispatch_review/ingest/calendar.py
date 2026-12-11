"""Holiday calendar from the `holidays` package (US federal + New York State)."""
from __future__ import annotations

from pathlib import Path

import holidays
import pandas as pd

from ..config import REFERENCE_DIR


def build_holidays(years: list[int], reference_dir: Path | None = None) -> Path:
    rows = []
    federal = holidays.country_holidays("US", years=years)
    ny = holidays.country_holidays("US", subdiv="NY", years=years)
    for day, name in sorted(ny.items()):
        rows.append({"holiday_date": day, "holiday_name": name,
                     "is_federal": day in federal, "source": f"python-holidays {holidays.__version__}"})
    out = (reference_dir or REFERENCE_DIR) / "holidays.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(out, index=False)
    return out

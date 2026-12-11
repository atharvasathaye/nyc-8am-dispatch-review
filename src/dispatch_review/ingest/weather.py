"""Hourly weather (Open-Meteo archive) and daily station observations (NOAA GHCN-D)."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd

from .. import config as cfg
from ..config import sources
from .http import get_json


def fetch_hourly(start: date, end: date, reference_dir: Path | None = None) -> Path:
    src = sources()["weather_hourly"]
    params = {
        "latitude": src["location"]["latitude"], "longitude": src["location"]["longitude"],
        "start_date": start.isoformat(), "end_date": end.isoformat(),
        "hourly": ",".join(src["hourly"]), "timezone": "America/New_York",
        "timeformat": "unixtime",  # DST-safe; converted to local wall-clock below
    }
    js = get_json(src["url"], params)
    df = pd.DataFrame(js["hourly"])
    ts = pd.to_datetime(df.pop("time"), unit="s", utc=True).dt.tz_convert("America/New_York")
    df.insert(0, "weather_hour_local", ts.dt.tz_localize(None))
    df.insert(1, "weather_hour_utc", ts.dt.tz_convert("UTC").dt.tz_localize(None))
    out = (reference_dir or cfg.REFERENCE_DIR) / "weather_hourly.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False)
    return out


def fetch_station_daily(start: date, end: date, reference_dir: Path | None = None) -> Path:
    src = sources()["weather_daily_station"]
    params = {"dataset": "daily-summaries", "stations": "USW00094728",
              "startDate": start.isoformat(), "endDate": end.isoformat(),
              "dataTypes": "PRCP,SNOW,SNWD,TMAX,TMIN,AWND", "units": "metric", "format": "json"}
    rows = get_json(src["url"], params)
    df = pd.DataFrame(rows)
    out = (reference_dir or cfg.REFERENCE_DIR) / "weather_station_daily.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False)
    return out

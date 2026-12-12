"""The weather, holiday and zone-shape fetchers, run against fake transports (no network)."""
from __future__ import annotations

import io
import json
import zipfile
from datetime import date

import pandas as pd
import pytest

from dispatch_review.ingest import calendar, weather


def test_hourly_weather_is_converted_to_local_time(isolated_env, monkeypatch):
    # 2026-03-08 spring forward: 06:00Z = 01:00 EST, 07:00Z = 03:00 EDT (02:00 local does not exist)
    payload = {"hourly": {"time": [1772949600, 1772953200], "temperature_2m": [1.0, 2.0],
                          "precipitation": [0.0, 0.5], "rain": [0, 0.5], "snowfall": [0, 0],
                          "snow_depth": [0, 0], "wind_speed_10m": [5, 6], "weather_code": [1, 61],
                          "cloud_cover": [50, 90]}}
    monkeypatch.setattr(weather, "get_json", lambda url, params: payload)
    out = weather.fetch_hourly(date(2026, 3, 8), date(2026, 3, 8))
    df = pd.read_csv(out)
    assert list(df["weather_hour_local"]) == ["2026-03-08 01:00:00", "2026-03-08 03:00:00"]


def test_station_weather_written(isolated_env, monkeypatch):
    rows = [{"DATE": "2026-03-08", "STATION": "USW00094728", "PRCP": "1.2", "TMAX": "8", "TMIN": "1"}]
    monkeypatch.setattr(weather, "get_json", lambda url, params: rows)
    assert pd.read_csv(weather.fetch_station_daily(date(2026, 3, 8), date(2026, 3, 8))).shape[0] == 1


def test_holidays_include_new_york_observances(isolated_env):
    df = pd.read_csv(calendar.build_holidays([2026]))
    names = " ".join(df["holiday_name"])
    assert "Thanksgiving" in names and "Independence Day" in names
    assert df["holiday_date"].is_unique


def test_shapefile_conversion(tmp_path):
    # geo packages are only needed by the data-refresh job (requirements-geo.txt); CI installs them
    shapefile = pytest.importorskip("shapefile")
    pytest.importorskip("pyproj")
    pytest.importorskip("shapely")

    from dispatch_review.ingest.geo import shapefile_to_geojson
    shp, shx, dbf = io.BytesIO(), io.BytesIO(), io.BytesIO()
    w = shapefile.Writer(shp=shp, shx=shx, dbf=dbf, shapeType=shapefile.POLYGON)
    for name, kind in [("OBJECTID", "N"), ("LocationID", "N"), ("zone", "C"), ("borough", "C")]:
        w.field(name, kind)
    x0, y0 = 988000, 213000  # Midtown Manhattan in EPSG:2263 feet
    w.poly([[[x0, y0], [x0, y0 + 2000], [x0 + 2000, y0 + 2000], [x0 + 2000, y0], [x0, y0]]])
    w.record(1, 161, "Midtown Center", "Manhattan")
    w.close()
    zpath = tmp_path / "taxi_zones.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        for ext, buf in (("shp", shp), ("shx", shx), ("dbf", dbf)):
            zf.writestr(f"taxi_zones/taxi_zones.{ext}", buf.getvalue())
    n = shapefile_to_geojson(zpath, tmp_path / "z.geojson", tmp_path / "c.csv")
    assert n == 1
    gj = json.loads((tmp_path / "z.geojson").read_text())
    lon, lat = pd.read_csv(tmp_path / "c.csv").loc[0, ["lon", "lat"]]
    assert gj["features"][0]["properties"]["zone"] == "Midtown Center"
    assert -74.0 < lon < -73.95 and 40.74 < lat < 40.77

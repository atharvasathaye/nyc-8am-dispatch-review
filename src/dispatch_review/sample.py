"""Generate a SYNTHETIC sample with the exact HVFHV schema, for the tests, CI and the offline demo.

Nothing produced here is ever reported as a result. It exists so the pipeline, the dbt
tests and the controlled-failure tests can run without network access, and it contains
known, planted defects (duplicates, negative waits, a DST-crossing trip, a planted delay
problem) whose detection the tests assert.
"""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

ZONES = [  # (id, borough, zone, service_zone)
    (1, "EWR", "Newark Airport", "EWR"),
    (4, "Manhattan", "Alphabet City", "Yellow Zone"),
    (7, "Queens", "Astoria", "Boro Zone"),
    (13, "Manhattan", "Battery Park City", "Yellow Zone"),
    (61, "Brooklyn", "Crown Heights North", "Boro Zone"),
    (79, "Manhattan", "East Village", "Yellow Zone"),
    (132, "Queens", "JFK Airport", "Airports"),
    (138, "Queens", "LaGuardia Airport", "Airports"),
    (161, "Manhattan", "Midtown Center", "Yellow Zone"),
    (264, "Unknown", "N/A", "N/A"),
    (265, "N/A", "Outside of NYC", "N/A"),
]
PLANTED: dict[str, Any] = {"zone": 79, "date": date(2026, 3, 18), "hours": range(17, 20), "extra_min": 9.0}
SCHEMA = pa.schema([
    ("hvfhs_license_num", pa.string()), ("dispatching_base_num", pa.string()),
    ("originating_base_num", pa.string()), ("request_datetime", pa.timestamp("us")),
    ("on_scene_datetime", pa.timestamp("us")), ("pickup_datetime", pa.timestamp("us")),
    ("dropoff_datetime", pa.timestamp("us")), ("PULocationID", pa.int32()),
    ("DOLocationID", pa.int32()), ("trip_miles", pa.float64()), ("trip_time", pa.int64()),
    ("base_passenger_fare", pa.float64()), ("tolls", pa.float64()), ("bcf", pa.float64()),
    ("sales_tax", pa.float64()), ("congestion_surcharge", pa.float64()),
    ("airport_fee", pa.float64()), ("tips", pa.float64()), ("driver_pay", pa.float64()),
    ("shared_request_flag", pa.string()), ("shared_match_flag", pa.string()),
    ("access_a_ride_flag", pa.string()), ("wav_request_flag", pa.string()),
    ("wav_match_flag", pa.string()), ("cbd_congestion_fee", pa.float64()),
])


def _month_trips(month: str, rng: np.random.Generator, per_day: int) -> pd.DataFrame:
    start = datetime.strptime(month, "%Y-%m")
    end = (start + timedelta(days=32)).replace(day=1)
    days = (end - start).days
    n = per_day * days
    real_zones = [z[0] for z in ZONES if z[0] < 264]
    pu = rng.choice(real_zones + [264], size=n, p=[0.06, 0.1, 0.12, 0.08, 0.12, 0.14, 0.1, 0.1, 0.17, 0.01])
    do = rng.choice(real_zones, size=n)
    day_off = rng.integers(0, days, size=n)
    hour = rng.choice(24, size=n, p=np.array([1,1,1,1,1,2,4,6,7,5,4,4,4,4,5,6,7,8,7,6,5,4,3,2]) / 98)
    minute = rng.integers(0, 3600, size=n)
    request = pd.to_datetime(start) + pd.to_timedelta(day_off, "D") + pd.to_timedelta(hour, "h") \
        + pd.to_timedelta(minute, "s")
    lic = rng.choice(["HV0003", "HV0005"], size=n, p=[0.72, 0.28])
    peak = np.isin(hour, [7, 8, 17, 18, 19])
    wait_min = rng.gamma(2.2, 1.9, size=n) + peak * 1.2 + np.isin(pu, [132, 138]) * 2.5
    req_date = request.date
    planted = (pu == PLANTED["zone"]) & (req_date == PLANTED["date"]) & np.isin(hour, list(PLANTED["hours"]))
    wait_min = wait_min + planted * PLANTED["extra_min"]
    pickup = request + pd.to_timedelta(np.round(wait_min * 60), "s")
    board = np.clip(rng.gamma(1.5, 0.5, size=n), 0.1, None)
    on_scene = pickup - pd.to_timedelta(np.round(board * 60), "s")
    on_scene = pd.Series(on_scene).where(lic == "HV0003")
    trip_s = rng.integers(300, 3600, size=n)
    miles = np.round(trip_s / 3600 * rng.uniform(6, 18, size=n), 2)
    fare = np.round(2.5 + miles * 2.1 + trip_s / 60 * 0.6, 2)
    wav = rng.random(n) < 0.004
    df = pd.DataFrame({
        "hvfhs_license_num": lic, "dispatching_base_num": np.where(lic == "HV0003", "B03404", "B03406"),
        "originating_base_num": np.where(lic == "HV0003", "B03404", None),  # type: ignore[call-overload]
        "request_datetime": request, "on_scene_datetime": on_scene.values, "pickup_datetime": pickup,
        "dropoff_datetime": pickup + pd.to_timedelta(trip_s, "s"),
        "PULocationID": pu.astype("int32"), "DOLocationID": do.astype("int32"),
        "trip_miles": miles, "trip_time": trip_s, "base_passenger_fare": fare,
        "tolls": 0.0, "bcf": np.round(fare * 0.025, 2), "sales_tax": np.round(fare * 0.08875, 2),
        "congestion_surcharge": 0.0, "airport_fee": np.where(np.isin(pu, [132, 138]), 2.5, 0.0),
        "tips": 0.0, "driver_pay": np.round(fare * 0.72, 2), "shared_request_flag": "N",
        "shared_match_flag": "N", "access_a_ride_flag": "N",
        "wav_request_flag": np.where(wav, "Y", "N"), "wav_match_flag": np.where(wav, "Y", "N"),
        "cbd_congestion_fee": 0.0,
    })
    # files are split by pickup month, like the real ones
    df = df[df["pickup_datetime"].dt.strftime("%Y-%m") == month].copy()
    # planted defects: 0.2% exact duplicates, 0.1% negative waits, 0.05% 3-hour "scheduled" waits
    dups = df.sample(frac=0.002, random_state=1)
    neg = df.sample(frac=0.001, random_state=2).index
    df.loc[neg, "pickup_datetime"] = df.loc[neg, "request_datetime"] - pd.Timedelta(minutes=3)
    sched = df.sample(frac=0.0005, random_state=3).index
    df.loc[sched, "pickup_datetime"] = df.loc[sched, "request_datetime"] + pd.Timedelta(hours=3)
    # boundary waits: exactly 0 s and exactly the 45-minute cap (both valid). Real TLC data has
    # them; the first fixture did not, and the histogram dropped the 45:00 trips (engineering log #16).
    edge = df.sample(n=6, random_state=4).index
    df.loc[edge[:3], "pickup_datetime"] = df.loc[edge[:3], "request_datetime"]
    df.loc[edge[3:], "pickup_datetime"] = df.loc[edge[3:], "request_datetime"] + pd.Timedelta(minutes=45)
    df.loc[edge, "on_scene_datetime"] = df.loc[edge, "pickup_datetime"]
    df.loc[edge, "dropoff_datetime"] = df.loc[edge, "pickup_datetime"] + pd.Timedelta(minutes=10)
    # the late-pickup threshold: 600 s exactly is on time, 601 s is late (metric contract)
    thr = df.drop(index=edge).sample(n=4, random_state=5).index
    df.loc[thr[:2], "pickup_datetime"] = df.loc[thr[:2], "request_datetime"] + pd.Timedelta(seconds=600)
    df.loc[thr[2:], "pickup_datetime"] = df.loc[thr[2:], "request_datetime"] + pd.Timedelta(seconds=601)
    df.loc[thr, "on_scene_datetime"] = pd.NaT
    df.loc[thr, "dropoff_datetime"] = df.loc[thr, "pickup_datetime"] + pd.Timedelta(minutes=10)
    df = pd.concat([df, dups], ignore_index=True)
    if month == "2026-03":  # one trip spanning the spring-forward gap: 01:55 -> 03:05 = 10 real minutes
        row = df.iloc[[0]].copy()
        row["request_datetime"] = pd.Timestamp("2026-03-08 01:55:00")
        row["pickup_datetime"] = pd.Timestamp("2026-03-08 03:05:00")
        row["on_scene_datetime"] = pd.Timestamp("2026-03-08 03:03:00")
        row["dropoff_datetime"] = pd.Timestamp("2026-03-08 03:25:00")
        df = pd.concat([df, row], ignore_index=True)
    return df.sort_values("pickup_datetime").reset_index(drop=True)


def build(data_dir: Path, months=("2026-02", "2026-03"), per_day: int = 2500, seed: int = 7) -> dict:
    rng = np.random.default_rng(seed)
    raw = data_dir / "raw" / "trips"
    ref = data_dir / "reference"
    raw.mkdir(parents=True, exist_ok=True)
    ref.mkdir(parents=True, exist_ok=True)
    counts = {}
    for m in months:
        df = _month_trips(m, rng, per_day)
        pq.write_table(pa.Table.from_pandas(df, schema=SCHEMA, preserve_index=False),
                       raw / f"fhvhv_tripdata_{m}.parquet")
        counts[m] = len(df)
    pd.DataFrame(ZONES, columns=["LocationID", "Borough", "Zone", "service_zone"]).to_csv(
        ref / "taxi_zone_lookup.csv", index=False)
    rows = [{"LocationID": z[0], "lon": -73.95 + i * 0.01, "lat": 40.70 + i * 0.01, "area_sq_mi": 0.5}
            for i, z in enumerate(ZONES) if z[0] < 264]
    pd.DataFrame(rows).to_csv(ref / "taxi_zone_centroids.csv", index=False)
    hours = pd.date_range("2026-01-31 00:00", "2026-04-02 23:00", freq="h")
    wx = pd.DataFrame({"weather_hour_local": hours, "weather_hour_utc": hours + pd.Timedelta(hours=5),
                       "temperature_2m": 3.0, "precipitation": 0.0, "rain": 0.0, "snowfall": 0.0,
                       "snow_depth": 0.0, "wind_speed_10m": 10.0, "weather_code": 1, "cloud_cover": 40.0})
    wx.to_csv(ref / "weather_hourly.csv", index=False)
    days = pd.date_range("2026-01-31", "2026-04-02", freq="D")
    pd.DataFrame({"DATE": days.strftime("%Y-%m-%d"), "STATION": "USW00094728", "PRCP": "0.0",
                  "SNOW": "0.0", "TMAX": "6.0", "TMIN": "0.0"}).to_csv(ref / "weather_station_daily.csv", index=False)
    pd.DataFrame([{"holiday_date": "2026-02-16", "holiday_name": "Washington's Birthday", "is_federal": True}]
                 ).to_csv(ref / "holidays.csv", index=False)
    import hashlib
    files = {}
    for m, c in counts.items():
        digest = hashlib.sha256((raw / f"fhvhv_tripdata_{m}.parquet").read_bytes()).hexdigest()
        files[f"trips/{m}"] = {"status": "ok", "rows": c, "sha256": digest, "synthetic": True}
    (data_dir / "raw" / "_manifest.json").write_text(json.dumps({"files": files}, indent=2))
    return {"counts": counts, "planted": {**PLANTED, "date": str(PLANTED["date"]),
                                          "hours": list(PLANTED["hours"])}}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("data_dir", type=Path)
    ap.add_argument("--per-day", type=int, default=2500)
    args = ap.parse_args()
    print(json.dumps(build(args.data_dir, per_day=args.per_day), indent=2))

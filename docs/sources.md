# Data sources

Every external input, where it comes from, its terms, and how the pipeline uses it. The
machine-readable version the code reads is `config/sources.yml`; the column contract for the
trip files is `config/schema_contract.yml`. Sources were checked on 2026-12-11.

| Source | Publisher | Used for | Terms |
|---|---|---|---|
| [High Volume For-Hire Vehicle trip records](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page) (monthly Parquet, `fhvhv_tripdata_YYYY-MM.parquet`) | NYC Taxi & Limousine Commission | Every request, on-scene, pickup and dropoff time; zones; company licence; fares | Public NYC data, [NYC terms of use](https://www.nyc.gov/main/terms-of-use). TLC says it cannot guarantee accuracy or completeness. |
| [HVFHS data dictionary](https://www.nyc.gov/assets/tlc/downloads/pdf/data_dictionary_trip_records_hvfhs.pdf) (version dated 2025-03-18) | NYC TLC | Field definitions, licence codes | as above |
| [Trip record user guide](https://www.nyc.gov/assets/tlc/downloads/pdf/trip_record_user_guide.pdf) | NYC TLC | Caveats (publication lag, data quality) | as above |
| [Taxi zone lookup](https://d37ci6vzurychx.cloudfront.net/misc/taxi_zone_lookup.csv) and [zone shapes](https://d37ci6vzurychx.cloudfront.net/misc/taxi_zones.zip) | NYC TLC | Zone names, boroughs, centroids and areas (shapes are in EPSG:2263, reprojected to WGS84) | as above |
| [Open-Meteo Historical Weather API](https://open-meteo.com/en/docs/historical-weather-api) (Central Park, 40.7829 N, 73.9654 W; hourly) | Open-Meteo (ERA5 / ERA5-Land / ECMWF IFS) | Hourly precipitation, snowfall, temperature, wind | [CC BY 4.0](https://open-meteo.com/en/terms), attribution "Weather data by Open-Meteo.com"; the free API is for non-commercial use |
| [NOAA GHCN-Daily](https://www.ncei.noaa.gov/access/services/data/v1), station USW00094728 (NY Central Park) | NOAA NCEI | Independent daily check of the modelled weather (`rpt_weather_crosscheck`) | U.S. Government work, public domain |
| [python-holidays](https://github.com/vacanza/holidays) (`holidays` on PyPI), US federal and New York State | open-source package | Holiday flags in `dim_date` | MIT |

## Definitions taken from the TLC dictionary

- Licence numbers: HV0002 Juno, HV0003 Uber, HV0004 Via, HV0005 Lyft.
- `request_datetime`: when the passenger requested the ride. `on_scene_datetime`: when the
  driver arrived at the pickup location; the dictionary marks it as Accessible Vehicles-only,
  so the project measures how often it is usable (`on_scene_coverage`) and only splits a
  delay into dispatch and boarding time where coverage is at least 30%.
- `pickup_datetime` / `dropoff_datetime`: start and end of the trip.
- `PULocationID` / `DOLocationID`: TLC taxi zones; 264 and 265 are "Unknown" and "Outside of NYC".

**Wait** in this project is `pickup_datetime - request_datetime`. TLC does not publish a
"pickup delay" field, so this definition, its validity window (0 to 45 minutes) and the 10
minute "long wait" line are the project's choices, documented in `docs/methodology.md` and
tested for sensitivity (keeping 45-60 minute waits).

## How data reaches the warehouse

The development sandbox could not reach the TLC or Open-Meteo hosts, so downloads run in the
repository's own GitHub Actions workflow (`.github/workflows/data-refresh.yml`):

1. Download each month with retries, an ETag check (skip unchanged files) and an atomic write.
2. Check the file against `config/schema_contract.yml`. A missing required column or a type
   change fails that month and keeps the last good copy; unexpected new columns are reported.
3. Build the dbt project and export a compact snapshot of the aggregated tables (no
   trip-level rows) to the `data-snapshot` branch, together with the download manifest (URL,
   SHA-256 of each raw file, row count, schema hash and contract result per month).

Anyone can then rebuild every table, model and chart from the snapshot with
`python -m dispatch_review.pipeline build --snapshot`.

TLC publishes each month about two months after it ends, so "this morning's list" in this
project is a replay of historical mornings, not a live feed. See the limitations in the README.

# Engineering log: real failures, diagnoses and fixes

Everything here happened while building the project. Nothing is staged for effect.
Controlled-failure tests (deliberately broken inputs in isolated temp folders) live in
`tests/test_contract_and_ingest.py` and `tests/test_fault_injection.py`; this log records
the mistakes and surprises that were not planned.

| # | Date (UTC) | What failed | Diagnosis | Fix | Lesson |
|---|---|---|---|---|---|
| 1 | 2026-12-11 | Data downloads from the build environment were refused (HTTP 403 from the egress proxy) for the TLC CloudFront host and Open-Meteo. | The development sandbox only allows package registries and GitHub. | Moved the download step into the repository's own GitHub Actions workflow (`data-refresh.yml`), which commits a compact aggregated snapshot. Local work and CI build from that snapshot (`--snapshot`). | Separate "where raw data can be fetched" from "where analysis runs"; a snapshot contract makes both reproducible. |
| 2 | 2026-12-11 | `dbt build` failed to compile: `macro 'test_expression_is_true' takes no keyword argument 'column_name'`. | dbt passes `column_name` to generic tests declared under a column. | Added `column_name=None` to the test signature. | Generic tests must accept `column_name` even when they ignore it. |
| 3 | 2026-12-11 | A seed and a model were both named `dim_company` / `dim_hour`. | dbt node names must be unique across seeds and models. | Renamed seeds to `company_licenses` / `hour_dayparts`; the dims select from them. | Name seeds after their source, not their mart role. |
| 4 | 2026-12-11 | On the synthetic fixture, pure noise produced one or two "problems" almost every day at the first flag rule (performance effect >= 1 min and z >= 2). | Thousands of zone-daypart cells are tested per day; z >= 2 alone gives an expected false-positive count far above zero. | Kept the observation and made flag thresholds a measured choice (see methodology: injected-anomaly evaluation and the threshold sweep). | Ranking many cells is a multiple-testing problem; thresholds need an evaluation, not intuition. |
| 5 | 2026-12-11 | Unit test `test_fetch_month_records_manifest` failed: writing `<month>.parquet.new` raised FileNotFoundError on a fresh data folder. | `fetch_month` relied on the real downloader to create the `trips/` folder; any other downloader (or a future refactor) would crash on first run. | `fetch_month` now creates the folder itself. | Test the orchestration with a fake transport, not only the happy path. |

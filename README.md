# The 8 AM Dispatch Review

**Every morning, which five pickup-delay problems should an operations manager investigate first, why did they happen, and what should the team do about them?**

This project answers that question with NYC Taxi & Limousine Commission (TLC) High Volume For-Hire Vehicle (HVFHV) trip records: every Uber and Lyft trip in New York City, with request, driver-arrival and pickup timestamps. It turns about 21 million trips a month into a short, ranked, explained list for one person to act on before the morning stand-up.

It is built like a small internal analytics product: a tested dbt pipeline on DuckDB, an explainable priority score, a chronological model comparison that reports its misses, a Streamlit app, a Power BI-ready star schema, and an AI analytics agent that only answers from validated SQL and checks its own numbers before showing them.

> **Status.** The results in [reports/results.md](reports/results.md) are computed from real data: twelve months of TLC HVFHV trips, November 2025 to October 2026, 254.8 million trips. The download and aggregation run in this repository's own GitHub Actions workflow (the build sandbox could not reach the TLC download host) and commit only aggregates to the `data-snapshot` branch. CI runs the same pipeline on a synthetic fixture.

## What the year of data shows

- **Waits got longer.** The citywide mean wait rose from 4.66 minutes in November 2025 to 5.60 in October 2026, and the share of trips waiting more than 10 minutes from 5.9% to 10.7%. Almost all of the rise is slower service, not a different mix of trips: the mix effect never exceeds 0.03 minutes in any month.
- **Where:** outer-borough edges wait longest (Breezy Point 10.99 min, City Island 9.81, the Rockaways 7.7 to 8.3) and Manhattan least (4.82 min). Wheelchair-accessible requests wait 8.28 minutes against 5.36 for the rest.
- **When it repeats:** the most often flagged zone-dayparts are South Williamsburg AM peak (94 days), Bedford AM peak (86), Garment District PM peak (84), Midtown South PM peak (79) and Times Square PM peak (77).
- **Weather:** in the same zone, hour and weekday, wet hours wait 0.44 minutes longer with 3.5% more requests.
- **The driver-arrival leg dominates.** Driver-arrival times are present for 99.4% of Uber and 99.7% of Lyft trips. Uber riders spend 4.52 of their 5.46 minutes waiting for the driver to arrive (Lyft 4.20 of 5.13), and under a minute boarding.
- **Data quality:** 1.2% of Uber rows and 1.5% of Lyft rows have a pickup time before the request time; they are excluded from waits and counted. Duplicates and missing driver-arrival times are below 0.01%.

![Citywide mean wait by month](docs/figures/monthly_wait.png)

Every figure above is generated in [reports/results.md](reports/results.md); the charts are drawn from the same saved results by `scripts/figures.py`.

---

## What the manager gets

| Question | Where it is answered |
|---|---|
| What are today's top five problems? | *Priority list* page, `python -m dispatch_review.briefing` |
| Is this a real slowdown or just a different mix of trips? | *Root cause* page: shift-share split of excess wait into **mix effect** and **performance effect** |
| How bad, how many riders, how long has it lasted, how sure are we? | Priority score = severity, affected volume, persistence, confidence (weights and caps in `dbt_project.yml`) |
| What should the team do? | Each problem gets a primary driver (driver supply shortfall, pickup friction, demand surge, weather, slow dispatch, or unexplained) and the matching first check for the team |
| What happens if we fix it? | Scenario analysis: rider-minutes recovered if a flagged cell returned to its expected wait |
| Can I just ask? | *Ask the data* page and `python -m dispatch_review.agent "..."` |

## Architecture

```mermaid
flowchart LR
    subgraph Sources
        TLC[TLC HVFHV parquet<br/>monthly]
        Z[Taxi zones<br/>shapefile + lookup]
        W[Open-Meteo hourly<br/>NOAA GHCN-D daily]
        H[US federal + NY holidays]
    end
    subgraph Ingest["Ingest (Python, GitHub Actions)"]
        C[Schema contract<br/>retries, atomic writes,<br/>ETag change detection]
        M[Manifest<br/>SHA-256, rows, schema hash]
    end
    subgraph dbt["dbt on DuckDB"]
        S[staging]
        I[intermediate<br/>validate, dedupe, DST fix,<br/>incremental zone-hour<br/>with wait histograms]
        MA[marts<br/>dims + facts]
        R[reporting<br/>baseline, mix vs performance,<br/>flags, priority, actions]
    end
    SNAP[(data-snapshot branch<br/>aggregates only)]
    TLC & Z & W & H --> C --> M --> S --> I --> MA --> R
    MA --> SNAP
    SNAP --> APP[Streamlit app]
    R --> APP
    R --> BRIEF[Daily briefing]
    R --> AG[AI agent<br/>allow-listed SQL,<br/>answer verifier]
    MA --> PBI[Power BI export<br/>star schema + DAX]
    R --> AN[Analytics<br/>baselines vs anomaly vs ML,<br/>chronological validation]
```

Raw trip files (about 0.5 GB per month) are never committed. The refresh workflow downloads them, aggregates each month incrementally to zone-hour level (with a wait histogram, 1-minute bins up to 20 minutes, so percentiles can be recomputed at any roll-up), runs every dbt test, and commits only the aggregates to the `data-snapshot` branch. Local work, CI and the app all build from that snapshot.

## Quickstart

Requires Python 3.11+ (CI uses 3.12).

```bash
git clone <this repo> && cd nyc-8am-dispatch-review
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt -e .

# 1. Run the whole test suite on the synthetic fixture (no downloads)
#    (the shapefile test is skipped unless you also install requirements-geo.txt, as CI does)
pytest -q

# 2. Build the warehouse from the real-data snapshot (after the data-refresh workflow has run)
git fetch origin data-snapshot && git worktree add data/snapshot origin/data-snapshot
python -m dispatch_review.pipeline build --snapshot

# 3. Analyses, evaluation and the generated results report
python -m dispatch_review.analytics.explore
python -m dispatch_review.analytics.experiments          # 5 seeds, 1000 bootstrap resamples
python -m dispatch_review.agent.evals --out reports/results/agent_eval.json
python -m dispatch_review.report                         # writes reports/results.md
python scripts/figures.py                                # README charts from the same results

# 4. Use it
streamlit run app/streamlit_app.py
python -m dispatch_review.briefing --out reports/briefings
python -m dispatch_review.agent "Why was the AM peak slow in Astoria yesterday?" --show-evidence
python -m dispatch_review.powerbi --out exports/powerbi
```

**Reproducibility check (2026-12-12).** A fresh clone on Python 3.12, following the steps above exactly, rebuilt the warehouse from the snapshot (77 dbt checks passed, 2 warnings, 0 errors), passed the test suite and regenerated `reports/results.md` line for line, apart from the runtime. The JSON outputs differ only in the last digits of a few averages, from the order in which DuckDB adds numbers in parallel. The first attempt did not match; engineering log entries 21 and 22 say why and what changed.

To download and build from the raw files yourself (needs network access to the TLC host and about 6 GB of disk per month processed): `python -m dispatch_review.pipeline refresh --months 2026-03 2026-04`.

### Optional: the Claude-backed agent

The agent works fully offline with a deterministic planner. To let Claude plan the tool calls instead, set your own key and pick the provider:

```bash
export ANTHROPIC_API_KEY=...        # never committed; read from the environment only
python -m dispatch_review.agent "..." --provider claude
```

Both providers share the same tools, the same SQL guard and the same answer verifier. The evaluation numbers in this repository are for the offline provider; the Claude path has unit tests with a stubbed client but has not been scored on the 58-case suite.

## The app

Eight pages: **Overview**, **Priority list**, **Root cause**, **Geography**, **Trends**, **Ask the data**, **Daily briefing**, **Methods and evaluation**. Every page has a smoke test (`tests/test_app.py`) that renders it against the fixture warehouse.

App screenshots are not included yet: the build environment has no browser to capture them. To see the app on the real data, build from the snapshot and run `streamlit run app/streamlit_app.py` (Quickstart).

## How a problem is found and ranked

1. **Unit:** one taxi zone, one daypart (overnight, AM peak, midday, PM peak, evening), one service day.
2. **Wait:** request to pickup, in minutes. Trips with missing or impossible timestamps, or a gap over 45 minutes (likely scheduled), are excluded and counted.
3. **Expected wait:** the same zone, daypart and weekday over the previous four weeks, adjusted for today's trip mix by hour of day, company and wheelchair-accessible requests.
4. **Mix vs performance:** excess wait is split into the part explained by a different mix of trips and the part that is genuinely slower service. Only the performance part can flag a problem.
5. **Flag:** performance effect at least 1 minute and a z-score of at least 2 against the cell's own history, with at least 30 trips and at least two baseline days. Both thresholds were tested in a sweep against planted problems, including the false-discovery rate on days with nothing planted.
6. **Score:** 0.35 severity + 0.25 affected rider volume + 0.25 persistence over 7 days + 0.15 confidence, each capped and scaled to 0-1, so a manager can see why one problem outranks another.
7. **Driver and action:** dispatch time vs boarding time (where driver-arrival times are present), drop-offs in the previous hour as a supply proxy, demand change and weather decide the primary driver and the recommended first check.

Full detail: [docs/methodology.md](docs/methodology.md).

## Evaluation, and the 5x target

The prioritization is tested by **planting** delay problems of known size into held-out weeks of real data and measuring how many the method finds, how many false alarms it adds, and how close its ranking is to the truth. It is compared against a naive "highest average wait" list, a seasonal baseline, robust z-score, isolation forest, and gradient-boosted expected-wait models, all with chronological train, validation and test windows (8 weeks each) and nothing tuned on the test window.

The stretch target was a 5x improvement over a meaningful baseline. The report checks it two ways: against the naive list (missed problems and decoys removed), and against the **noise floor** of the expected-wait model, since no model can beat the irreducible noise of a 30-trip cell. If 5x is mathematically out of reach, the report says so and gives the ceiling. Results are written by code, from saved JSON, in [reports/results.md](reports/results.md); nothing in that file is typed by hand.

**Result on the test window (September 6 to October 31, 2026, 5 seeds): the 5x target was not met.**

| Measure | Naive or baseline | Production | Best found |
|---|---|---|---|
| Planted problems in the top five (recall@5) | 19.5% (highest wait) | 36.4% | 54.5% (LightGBM residual z) |
| Planted decoys in the top five | 0.7% | 0.5% | 0.2% (LightGBM residual z) |
| Excess rider-minutes a day covered by the top five | 10,077 (highest wait) | 21,947 (2.2x) | 29,766 (raw excess rider-minutes) |
| Expected-wait error, mean absolute (min) | 0.572 (4-week baseline) | 0.570 | 0.467 (LightGBM, 1.22x) |

![Planted problems found in the daily top five](docs/figures/detection_recall.png)

![Excess rider-minutes covered by each list](docs/figures/rider_minutes.png)

The noise floor puts the largest possible improvement in expected-wait error at about 5.6x, so 5x was possible in principle; LightGBM closed about a fifth of that gap (22%). The production score is not the best ranker on either recall or rider-minutes. It is kept as the default because every part of it can be read in SQL and on the page, and its decoy rate stayed low (0.5%); the comparison is reported rather than hidden.

## Data quality and failure handling

| Risk | Handling | Test |
|---|---|---|
| Duplicate trips | Identical trips (company, dispatching base, request, pickup and drop-off times, zones, miles, fare) within a month are flagged and counted once | fixture with planted duplicates |
| Missing or impossible timestamps | Flagged per trip, excluded from waits, counted per month | `int_dq__monthly`, dbt bounds tests |
| DST gaps and repeats | Waits crossing a clock change are corrected; ambiguous fall-back trips are excluded | fixture includes a DST-crossing trip |
| Outliers | 45-minute cap; the sensitivity analysis re-runs the top five with the tail to 60 minutes included | `experiments` sensitivity table |
| Schema change | Contract in `config/schema_contract.yml`; a missing column or a type change fails that month; incremental models use `on_schema_change: fail` | `test_contract_and_ingest.py` |
| Download failure | Retries with backoff; partial refresh keeps the last good month and exits 3 | `test_fault_injection.py` |
| Wrong numbers that still look plausible | Percentiles checked against exact order statistics; Power BI facts checked against the reporting layer | `test_pipeline_fixture.py`, `test_powerbi.py` |

Real mistakes found while building, with the fix and the lesson, are in [docs/engineering-log.md](docs/engineering-log.md).

## Repository layout

```
config/        settings, schema contract, source registry
src/dispatch_review/
  ingest/      TLC, zones, weather, holidays, manifest, contract
  pipeline.py  refresh | build | export | restore
  analytics/   panel, detectors, expected-wait models, planted problems, experiments, explore
  agent/       tools, SQL guard, verifier, offline planner, Claude loop, 58-case evaluation
  briefing.py  daily briefing (Markdown + JSON)
  powerbi.py   star-schema export
  report.py    generates reports/results.md
dbt/           staging -> intermediate -> marts -> reporting, tests and macros
app/           Streamlit app
tests/         unit, controlled-failure, end-to-end and app smoke tests
docs/          methodology, sources, data dictionary, Power BI model, decisions, engineering log
.github/       ci.yml (lint + tests), data-refresh.yml (real data -> snapshot)
```

## Documentation

- [Methodology](docs/methodology.md): definitions, mix adjustment, flag rule, score, models, validation, limitations
- [Sources and licences](docs/sources.md): every dataset with its URL, terms and how it is fetched
- [Data dictionary](docs/data-dictionary.md): generated from the warehouse; a test fails if a column is undocumented
- [Power BI model](docs/powerbi-model.md): tables, relationships and DAX measures
- [Decisions](docs/decisions.md): the architectural choices and what was rejected
- [Engineering log](docs/engineering-log.md): real failures, diagnoses and fixes

## Limitations

- **Wait is request to pickup.** TLC's data dictionary describes `on_scene_datetime` (driver arrival) for wheelchair-accessible trips, but in this period it is present for over 99% of trips from both companies, so the dispatch vs boarding split is available almost everywhere. Because driver arrival is about four-fifths of every wait, "slow dispatch" ends up as the label for a slower driver arrival that the supply, demand and weather signals do not explain: 42% of flags carry it.
- **No supply data.** Driver counts and app-side dispatch decisions are not public. Drop-offs in the zone in the previous hour stand in for available drivers, so a "supply shortfall" is a lead to check, not a measurement. The proxy is weak: mean wait falls from 6.06 to 5.15 minutes across the lower half of supply ratios and stays between 5.15 and 5.33 above it.
- **The flag z-score is optimistic.** It uses within-cell sampling error only, and real day-to-day variation is larger: on the test window the mirror estimate of false discoveries is 36% to 44% at every threshold from z = 2 to z = 5. The ranking, not the flag, decides the top five, and the planted-case evaluation scores the ranking.
- **Edges of the window.** Trips requested late on October 31, 2026 and picked up after midnight sit in the unloaded November file, so the last hour of the last day is missing its longest waits.
- **Publication lag.** TLC publishes a month about two months after it ends, so this is a review of the most recent published days run as if it were a daily process; the daily briefing is designed for a live feed with the same schema.
- **Zone level.** 263 taxi zones; problems smaller than a zone or a daypart are not visible.
- **Weather** is one station and one grid point for the whole city, so it can explain city-wide spikes but not a local downpour.
- **Open-Meteo** data is CC BY 4.0, and its free API is for non-commercial use. This is a non-commercial portfolio project.

## Licence

Code: MIT. Data: see [docs/sources.md](docs/sources.md) for each source's terms.

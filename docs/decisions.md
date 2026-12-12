# Decisions

Short records of the choices that shape this project: what was decided, why, and what was rejected. Each one names the trade-off it accepts.

### 1. DuckDB + dbt, not a cloud warehouse

**Decision.** Build every layer in dbt on a single DuckDB file.
**Why.** A reviewer can clone the repository and rebuild the whole warehouse on a laptop with no account, no credentials and no cost. dbt gives the same staging, intermediate, marts and reporting structure, tests and lineage that a Snowflake or BigQuery team would use, so the models port with adapter changes only.
**Rejected.** A hosted warehouse (credentials in a public portfolio, cost, and a reviewer can't run it); pandas-only transforms (no lineage, no declarative tests).
**Accepted cost.** One writer at a time, and DuckDB's rule that every connection to a file in one process shares the same settings (see engineering log #13).

### 2. Download in GitHub Actions, analyse from a committed snapshot

**Decision.** The `data-refresh` workflow downloads the raw TLC, weather and zone files, aggregates them, and commits only the aggregates to a `data-snapshot` branch. Everything else builds from that snapshot.
**Why.** The build sandbox could not reach the TLC download host (engineering log #1), and raw HVFHV files are about 0.5 GB a month, too large to commit. Splitting "where raw data is fetched" from "where analysis runs" makes both reproducible: the snapshot has a manifest with the SHA-256, row count and schema hash of every source file.
**Rejected.** Committing raw parquet (size); Git LFS (the free storage and bandwidth quota is far below one month of raw files); asking a reviewer to download 6 GB per month before seeing anything.
**Accepted cost.** Trip-level questions can't be answered from the snapshot; the zone-hour grain is the floor.

### 3. Zone-hour aggregates with a wait histogram, not stored percentiles

**Decision.** The incremental model keeps counts, sums, sums of squares and a 25-bin wait histogram per zone, hour, company and wheelchair-accessible flag.
**Why.** Sums and histograms add up, so means, variances and p50/p90 can be recomputed at any roll-up (borough, city, daypart, day) without the trips. Stored percentiles don't add.
**Rejected.** Storing p50/p90 per cell (wrong when rolled up); keeping trip-level data in the warehouse (size).
**Accepted cost.** Percentiles are interpolated within a bin (exact to the minute below 20 minutes, to 5 minutes above). A test checks them against exact order statistics on the fixture (engineering log #8).

### 4. Schema changes fail loudly

**Decision.** A contract (`config/schema_contract.yml`) checks each month's columns and type families before loading; the incremental model uses `on_schema_change: fail`; a changed contract means a full rebuild.
**Why.** TLC has added columns before (`cbd_congestion_fee` in January 2025). A silent schema drift in an incremental model gives wrong numbers for some months only, which is the hardest kind of error to notice.
**Rejected.** `append_new_columns` (keeps running but mixes definitions across months).

### 5. Split excess wait into mix and performance before flagging

**Decision.** Only the performance effect (actual wait minus the wait expected for today's mix of hours, companies and accessible requests at baseline rates) can flag a problem.
**Why.** A zone can look slower because more of its trips came in a slower hour or from a slower company. That is not something an operations team can fix by repositioning drivers, and sending them after it wastes the morning.
**Rejected.** Flagging on raw wait change (mixes the two); a black-box anomaly score as the flag (can't be explained to a manager in one sentence).

### 6. An explainable score with fixed weights, and a measured flag threshold

**Decision.** Priority = 0.35 severity + 0.25 volume + 0.25 persistence + 0.15 confidence, each capped to 0-1. The flag thresholds (1 minute, z >= 2, 30 trips) are kept only after a sweep against planted problems and a false-discovery check.
**Why.** A manager has to be able to see why problem 2 outranks problem 3. The weights are a judgment call, so the sensitivity analysis reports how much the top five changes when each weight moves by 50% or when they are equal.
**Rejected.** A learned ranking model (no labelled outcomes exist in public data).

### 7. Evaluate by planting problems in held-out real weeks

**Decision.** Detection is scored by injecting delays of known size, location and duration into the test window, then measuring recall, false alarms and ranking quality, against a naive "highest wait" list and the other methods.
**Why.** Public data has no ground truth for "this was a real operational problem". Planting known problems into real noise gives a label without inventing one, and the same planted cases are used for every method, so the comparison is fair.
**Accepted cost.** Results describe how well the method finds problems shaped like the planted ones. The error analysis reports which shapes it misses.

### 8. The agent can only answer through validated tools, and its answers are checked

**Decision.** The agent has seven tools (find a zone, priorities, explain a problem, trend, city summary, data coverage, and a SQL tool limited to allow-listed tables on a read-only connection with external access off). Every figure in the final answer must match a figure in the logged tool results, and every recommendation must match a returned problem's driver; otherwise the answer is withheld.
**Why.** An operations manager acts on the number. A fluent wrong number is worse than "I can't answer that".
**Rejected.** Free-form text-to-SQL over the whole warehouse (unbounded, unverifiable); retrieval over documentation (the questions are about numbers, not text).

### 9. A manual tool loop for the Claude path, plus an offline planner

**Decision.** The Claude provider runs a manual tool-use loop rather than the SDK's tool runner, and a deterministic offline planner uses the same tools.
**Why.** The manual loop lets every call be validated before it runs and every result be logged as evidence, and it forces the final answer through `submit_answer` for verification. The offline planner makes the agent, its 58-case evaluation and CI run with no API key, so a reviewer can reproduce the scores.
**Accepted cost.** The offline planner covers the question patterns in the evaluation, not open-ended phrasing. The Claude path is covered by unit tests with a stubbed client; it has not been scored on the evaluation suite.

### 10. Results are generated, never typed

**Decision.** `reports/results.md` is written by `python -m dispatch_review.report` from the JSON that the analyses save. A synthetic run says so on its first line.
**Why.** It removes the chance of a hand-edited number drifting from the code that produced it, and it makes a missed target show up as plainly as a met one.

### 11. Rework to the late-pickup question (Dec 12)

The project now answers one Monday question: did the share of completed rides with a pickup
delay over 10 minutes rise because comparable places and hours got worse, or because of ride
mix? The 10 minute line and the limit of five reviews a week are hypothetical rules for this
project, not any company's policy. Late means `pickup_datetime - request_datetime > 600`
seconds; exactly 600 is on time. The full contract is `docs/metric_contract.md`.

Deviations from the brief, kept on purpose:

- **Repository.** The brief names a new repository; the work continues in this one so its
  history, CI and data workflow stay in one place.
- **Period.** The brief targets January to December 2025. This project uses the twelve months
  November 2025 to October 2026, the latest twelve TLC had published when the work started.
- **Earlier daily-wait pages.** They stay in the app under "earlier version" because their
  tests and docs still pass; the new pages come first.

### 12. Fixed rules before looking for reversals

The "challenge this alert" search uses rules fixed in `reliability/challenge.py` before any
real data was read: an alert is a rise of at least 2 points; a reversal means the mix-held
change has the opposite sign; attenuation means it shrinks by at least half. Every result
reports how many comparisons were searched and is labelled exploratory.

### 13. A second round of rankings, scored on a holdout already seen (Dec 12)

After round one, 14 forecasting rankings were added in `reliability/forecast.py`: smoothed past
excess, shrinkage toward the city-wide trend, blends of last week's excess with that trend, and
ridge, LightGBM and LightGBM ranking models refitted every week on earlier weeks only. The one
carried forward is the best on development weeks, chosen in code (`forecast.choose`), and a test
checks that changing holdout results cannot change the choice.

**Accepted cost.** The round-one holdout results were seen before this round was built, so the
holdout is not blind for round two. The report says so. Other methods that did better on the
holdout are listed but not adopted, because picking one now would be choosing on the holdout.
**Outcome.** The development winner (last week's excess plus the city trend times volume, 1.02x
there) captured 0.79x the strongest simple ranking on the holdout. The decision stays hold.

# Methodology

The question: **every morning, which five pickup-delay problems should an operations
manager investigate first, why did they happen, and what should the team do?**

This document explains each step from trip records to the ranked list, the choices behind
it, and how those choices are tested. Measured results live in `reports/results.md`, which
is generated from `reports/results/*.json` so that no number in the write-up is typed by hand.

## 1. Unit of analysis

A **problem** is a *zone x daypart x day* cell: for example "JFK Airport, PM peak (4-8 PM),
Tuesday 12 March". That grain matches how dispatch teams act (they position drivers for an
area and a part of the day), and it keeps cells large enough to measure.

Dayparts: overnight 0-6, AM peak 6-10, midday 10-16, PM peak 16-20, evening 20-24.

## 2. Measuring a delay

- **Wait** = pickup time - request time, per trip.
- **Valid wait:** both timestamps present, not a duplicate record, wait between 0 and 45
  minutes, and not in the repeated 1 AM hour at the fall DST change, where local times are
  ambiguous. Spring-forward waits that cross the missing hour are corrected by 60 minutes.
- **Long wait:** more than 10 minutes.
- Everything else is counted, not dropped silently: each cell carries how many requests were
  excluded and why (`int_dq__monthly` keeps the monthly totals per reason).
- Duplicates: identical trips (same licence, dispatching base, request, pickup and dropoff
  times, zones, miles and fare) within a source month keep one copy.
- Medians and 90th percentiles come from a 25-bin wait histogram stored with each hourly
  aggregate, so they stay additive across hours, companies and zones. They are checked
  against exact order statistics from trip-level data in the tests.

The 45-minute cut is a judgement: longer gaps are more often scheduled rides or data errors
than a rider waiting at the curb. Because it is a judgement, the analysis re-runs with waits
of 45-60 minutes kept and reports how much the ranked list changes.

## 3. The expectation: what should this cell's wait have been?

**Baseline:** the same zone and daypart on the same weekday in each of the previous four
weeks (d-7, d-14, d-21, d-28). Same weekday removes the weekly cycle; four weeks is long
enough to be stable and short enough to track seasonal drift. A cell needs at least two of
the four baseline days to be judged.

**Mix adjustment.** A cell's average wait can rise without any part of the service getting
worse, simply because more of today's trips fell in slow hours, on a slower company or were
wheelchair-accessible requests. Each cell is split into components (hour x company x WAV
request). The expected wait is today's component mix priced at each component's own baseline
wait:

```
expected = sum_k  n_k(today) x baseline_wait_k  /  sum_k n_k(today)
```

Then the change from baseline splits exactly into two parts:

```
actual - baseline = (expected - baseline)  +  (actual - expected)
                  =    mix effect          +  performance effect
```

The **mix effect** is a change in *who* was riding and *when*. The **performance effect** is
a change in how long the same kind of trip waited, which is what an operations team can act
on. Ranking uses only the performance effect. This is a standard shift-share decomposition;
it does not prove cause, but it stops the list from chasing changes in demand composition.

**Uncertainty.** `effect_se_min` is the Welch standard error of today's mean minus the
baseline mean, built from the stored sums of squares. `performance_z = performance effect /
effect_se_min`.

## 4. Flagging a problem

A cell is flagged when all of these hold:

| Rule | Why |
|---|---|
| Known zone (not 264/265) | Unknown zones cannot be acted on |
| At least 2 baseline days | No expectation without history |
| At least 30 valid trips | Small cells are mostly noise |
| Performance effect >= 1 minute | Smaller changes are not worth a manager's morning |
| performance_z >= 2 | The change is large relative to its own noise |

Thousands of cells are tested every day, so z >= 2 alone would flag noise every day. The
threshold is therefore measured, not assumed: the experiments report an empirical false
discovery estimate (how many cells look equally "improved", which under no change is a
mirror image of the noise) and recall at different thresholds. See section 8.

## 5. Ranking: the priority score

Each flagged cell gets four component scores between 0 and 1:

| Component | Weight | Definition | Question it answers |
|---|---|---|---|
| Severity | 0.35 | performance effect / 5 min, capped at 1 | How much worse is each trip? |
| Volume | 0.25 | ln(1 + valid trips) / ln(2001), capped at 1 | How many riders are affected? |
| Persistence | 0.25 | days flagged in the last 7 / 7 | Is it recurring or a one-off? |
| Confidence | 0.15 | z / 6 capped at 1, times the share of requests with a valid wait | How sure are we, and is the data clean? |

`priority score = 0.35 severity + 0.25 volume + 0.25 persistence + 0.15 confidence`

The score is deliberately simple: a manager can see why a problem is first, and each
component maps to a follow-up question. Volume is logged so that a large zone does not win
on size alone. The weights are a starting point, not a result; the sensitivity analysis
re-ranks with equal weights, without persistence and with other thresholds, and reports
how much the top five changes (Jaccard overlap by day).

The 8 AM list is ranks 1 to 5 per review date. All of it is computed in dbt
(`rpt_daily_priorities`), so the dashboard, the briefing, the AI agent and the Power BI
export read the same numbers.

## 6. Likely cause and first action

A rule-based classifier picks the most likely driver from the cell's own signals, in this
order:

| Driver | Signal | First action |
|---|---|---|
| Driver supply shortfall | Dispatch time explains >= 60% of the performance effect and dropoffs in the previous hour per request fell >= 10% | Check driver positioning; pull supply from nearby zones with surplus dropoffs |
| Pickup friction | Boarding time (on-scene to pickup) explains >= 50% | Sample long arrival-to-pickup trips; check pickup points, curb access, rider notifications |
| Demand surge | Requests >= 25% above baseline | Look for an event or transit disruption; add it to the event calendar if it recurs |
| Weather | >= 2 wet hours or any snow in the daypart | Review whether the wet-weather playbook started early enough |
| Slow dispatch | Dispatch time explains >= 60% without a supply drop | Check dispatch radius and matching settings |
| Unexplained | none of the above | Review trip-level records before acting |

Dispatch and boarding rules only apply where at least 30% of trips have a usable on-scene
time. TLC documents on-scene time for wheelchair-accessible trips, but from November 2025 to
October 2026 it is present for 99.4% of Uber and 99.7% of Lyft valid trips, so the rule rarely
binds. Driver arrival is about four-fifths of the average wait, which makes slow dispatch the
label for any slower driver arrival the supply, demand and weather signals do not explain. Dropoffs in the previous hour are a proxy for available drivers, not a count of them;
TLC data has no driver-availability field. The classifier is a triage aid for the person
investigating, not a causal claim, and the dashboard shows the signals behind every label.

## 7. Comparing detection methods and expected-wait models

**Methods compared on the same cells** (`analytics/methods.py`): highest wait, biggest
increase, increase z-score, raw excess rider-minutes, trailing 28-day z-score, the
production mix-adjusted z-score, a model-residual z-score, and an isolation-forest anomaly
score.

**Expected-wait models** (`analytics/models.py`): yesterday, same weekday last week, trailing
28-day mean, the 4-week same-weekday baseline, the mix-adjusted expectation, ridge
regression and LightGBM on leakage-safe features. Features may use earlier dates and
same-day context a manager has at 8 AM the next morning (volume and its mix, weather,
holidays, dropoffs). Same-day waits, dispatch and boarding times are outcomes and are never
features.

**Chronological validation.** Four warm-up weeks fill the baselines, then train, then 8
weeks of validation (early stopping, threshold choice), then 8 weeks of test, scored once
with every choice fixed. No random splits.

**Accuracy metric and its floor.** Models are scored by trip-weighted mean absolute error of
the cell's mean wait. Each observed cell mean is itself an average of n noisy trips, so no
model can do better than the sampling-noise floor `sqrt(2/pi) x sd / sqrt(n)`. The floor
turns the brief's "5x better than baseline" stretch target into a checkable statement: the
largest possible improvement factor is baseline error / floor. The results report both the
achieved factor and that ceiling, whether or not 5x is reachable.

## 8. Evaluating detection without labels

There is no ground truth for "this was a real operational problem", so detection is scored
on **planted cases in real data** (`analytics/inject.py`):

- **Problems:** every valid trip in a chosen cell waits d extra minutes (d = 1, 2, 3, 5).
  The stored sums shift exactly: S' = S + n d, Q' = Q + 2 d S + n d^2.
- **Decoys:** the cell's slowest components get three times as many trips with unchanged
  per-trip waits. The average rises, but nothing got slower, so a good method should not
  escalate it.

Each method is scored on recall@5 (share of planted problems in that day's top five) and
decoy rate@5, across 5 seeds, with 95% confidence intervals from 1,000 bootstrap resamples
of whole dates (keeping same-day cells together). Results are broken down by size of the
planted delay, daypart, volume band and noise band, which is the error analysis: where the
method misses and why.

## 9. Scenario analysis

"What is fixing the list worth?" is measured in **rider-minutes of performance-driven
excess wait**: max(performance effect, 0) x valid trips. For each list (production top five
and the alternatives) the analysis reports excess rider-minutes per day covered by the list,
its share of all excess in the city, and rider-hours per 30 days if 25%, 50% or 100% of the
listed excess were resolved, each with a bootstrap interval.

These are ceilings, not forecasts: they assume the listed problem could be fixed on the day
and that fixing it does not move the delay elsewhere. They are reported as rider time, not
money, because converting to dollars would need assumptions this data cannot support.

## 10. The AI analytics agent

The agent answers questions with numbers only from tools that query the warehouse:

- **Controlled tools:** find a zone, priorities for a date, explain a problem, zone trend,
  city summary, data coverage, and a read-only SQL tool.
- **Validated SQL:** queries are parsed with sqlglot, must be a single read-only SELECT on an
  allow-list of tables, get a row limit, and run on a read-only connection with external file and
  network access switched off.
- **Evidence check:** every figure, zone, date and action in a draft answer is matched
  against the tool results recorded for that question. In the Claude path, unsupported
  figures trigger one retry; if the draft still fails, the agent says it couldn't back every figure and shows
  nothing else.
- **Two providers:** a deterministic offline planner (default, used in CI and tests) and a
  Claude tool-calling loop. The Claude path uses the same tools and the same check, and falls
  back to the offline planner when the API is unavailable.

**Evaluation** (`agent/evals.py`): 58 cases generated from an answer key computed with
independent SQL, covering priorities by date, explanations, trends, city summaries, coverage,
13 questions that must be refused (unknown zones, dates outside the data, personal data,
forecasts, write requests, off-topic, driver pay) and 10 hostile SQL statements that must be
blocked. Scores: pass rate, numerical accuracy, refusal accuracy, SQL block rate, share of
shown answers with unsupported claims, and a mutation test that plants wrong numbers, zones,
actions, recommendations and dates into correct answers to check the verifier catches them.

## 11. The daily briefing

`python -m dispatch_review.briefing --date YYYY-MM-DD` writes the morning note: citywide wait
vs the same weekday, the top five with cause and action, repeat problems (flagged on 3 or
more of the last 7 days) and data checks. It is assembled from the same tools as the agent,
and the whole text is passed through the same evidence check before it is saved.

## 12. What this method cannot do

- It explains delays relative to the recent past; a zone that has been slow for months is
  "normal" to a 4-week baseline. The dashboard's trend page is where that shows up.
- Dropoffs are a proxy for supply; there is no driver-availability data.
- Drivers and causes are triage hints from observed signals, not causal estimates.
- TLC publishes with a lag of about two months, so the project replays historical mornings.
- Planted-case recall measures detection of the kinds of problems that were planted; real
  problems may look different.

## 13. What the real data changed

The method was designed and tested on a synthetic fixture before any real month was loaded.
Running it on twelve real months (`reports/results.md`) showed five things the fixture could
not:

- **On-scene time is nearly complete** (see section 6), so dispatch vs boarding is available
  almost everywhere, and the slow-dispatch label carries 42% of flags.
- **The supply proxy is weak.** Mean wait falls from 6.06 to 5.15 minutes across the lower
  half of the supply-ratio distribution and is flat above it.
- **The flag z-score is overdispersed.** It uses within-cell sampling error only. On the test
  window the mirror estimate of false discoveries is 36% to 44% at every threshold from z = 2
  to z = 5; on the validation window, after the June peak, the city got faster against its
  baseline and the mirror estimate passes 100%, so it is not a usable null there. The top
  five is decided by the ranking, which the planted-case evaluation scores directly.
- **The production score is not the best ranker.** On the test window it found 36.4% of
  planted problems against 19.5% for the highest-wait list, and covered 2.2x its excess
  rider-minutes. A LightGBM residual z-score found 54.5% with 0.2% decoys, and ranking by raw
  excess rider-minutes covered the most delay. The production score stays the default because
  it is explainable in SQL; the alternatives are reported next to it.
- **The 5x target was not met.** The best expected-wait model is 1.22x better than the
  baseline, against a noise-floor ceiling of about 5.6x.

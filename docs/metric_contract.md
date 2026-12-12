# Metric contract: late pickups

This is the definition every number in the late-pickup analysis follows. The code version is
`src/dispatch_review/reliability/contract.py`; `tests/test_contract_doc.py` checks that the two
agree. The ten-minute line and the five weekly reviews are **hypothetical operating rules**
chosen for this replay. They are not any company's policy.

## The measure

| Item | Definition |
|---|---|
| Wait | `(pickup_datetime - request_datetime)` in seconds, after the clock-change correction below. Shown in minutes as seconds / 60. |
| Late pickup | wait **> 600 s**. A wait of exactly 600 s is on time; 601 s is late. |
| Late share | late rides / included rides, always as a ratio of sums over the cells being reported. Never an average of shares. |
| Cohort | **pickup hour** in the pickup zone. "Yesterday" means rides picked up yesterday. |
| Provider | the HVFHS licence (`HV0003` Uber, `HV0005` Lyft; Juno and Via do not appear in the window). |
| `on_scene_datetime` | never used in place of pickup. It is missing for most Lyft rides, so it only appears as a secondary flag. |

### Why the pickup cohort, and how it differs from the request cohort

A ride requested at 07:55 and picked up at 08:12 belongs to the 08:00 pickup hour but the 07:00
request hour. The request cohort answers "were people who asked at 7 served on time"; the pickup
cohort answers "of the rides that started in this hour, how many had waited too long". The
dashboard question is about completed rides yesterday, so the pickup cohort is primary. Two
consequences: late rides drift into later hours (a pickup hour carries some of the previous
hour's backlog), and the request cohort near midnight on the last day of a file month needs the
next file. `int_trips__request_cohort_city` keeps the city-wide request-hour late share so
`reports/reliability.md` can show the gap between the two by hour.

## What counts: the reconciliation waterfall

Every raw record gets exactly one primary status, tested in this order, so the counts are
disjoint and add up to the raw total (dbt test on `int_trips__pickup_cohort`):

1. `duplicate`: the same licence, base, request, pickup, dropoff, zones, miles and fare as an
   earlier record in the same file. The first copy is kept.
2. `missing_pickup`: no pickup time.
3. `missing_request`: no request time (no wait can be computed).
4. `unknown_zone`: pickup zone outside 1-263 (264 Unknown, 265 Outside NYC).
5. `dst_ambiguous`: requested in the repeated 01:00 hour on the November clock change and
   picked up after it, so the true wait cannot be known.
6. `negative_wait`: pickup before request.
7. `included`: everything else.

Included rides carry **secondary flags** that are reported, never used to drop rides: wait over
60 minutes, wait over 120 minutes, missing `on_scene_datetime`, clock-change corrected, and
pickup outside the file's month.

Long waits are **kept**. The sensitivity tables recompute every headline number twice more:
excluding included rides that waited over 60 minutes, and over 120 minutes.

**Duplicates.** Before choosing to drop them, the pipeline records how many duplicates would
otherwise have been included and how many of those were late, so the duplicate policy's effect
on the late share is measured (`reports/reliability.md`, "Duplicate sensitivity").

**Clock changes.** In spring, a ride requested 01:55 and picked up 03:05 waited 10 minutes, and
the correction subtracts an hour. In autumn, waits that straddle the repeated hour are corrected
where the order of events makes it certain and marked `dst_ambiguous` where it does not. The
pickup hours 01:00-03:59 on 2025-11-02, 2026-03-08 and 2026-11-01 are reported with and without.

## Grains

| Table | Grain |
|---|---|
| `dim_date`, `dim_zone`, `dim_company` (provider) | one row per date, zone, provider |
| `int_trips__pickup_cohort` / `fct_pickup_zone_hour` | file month x pickup hour x pickup zone x provider |
| weekly alert candidates | complete Monday-Sunday week x zone |
| decomposition components | week x zone x time band x provider |
| alert evidence, replay outcomes, review log | week x zone (x method for replay) |

Time bands are the daypart (overnight 0-5, AM peak 6-9, midday 10-15, PM peak 16-19,
evening 20-23) split by weekday and weekend: 10 bands.

## Baselines and support

* **Daily context** (the 8 AM screen): yesterday against the **8 preceding same weekdays**.
* **Weekly ranking**: the last complete Monday-Sunday week against the **8 weeks before it**.
* A zone is ranked only with at least **200 rides in the week and 800 in the 8 baseline
  weeks**. Coverage is also reported at 100/400 and 500/2000.
* No rate is displayed for a cell with **fewer than 30 rides**.

## The decomposition

For cells c with ride shares w (summing to 1 in each period) and late rates r:

    mix    = sum_c (w1 - w0) * (r1 + r0) / 2
    within = sum_c (r1 - r0) * (w1 + w0) / 2
    raw change = s1 - s0 = mix + within        (exact on common support)

Cells are zone x band x provider for the city and band x provider inside one zone. A cell with
rides in only one period has no rate to compare: the split is computed on common-support cells
with renormalised shares, and the difference from the raw change is reported as the
**residual**. Two cross-checks are reported: a coarser grouping, and baseline-weighted
standardisation, `sum_c w0 * (r1 - r0)`. A second, independent implementation in SQL
(`reliability/check.py`) recomputes the split for every zone-week of the real data.

Fixture (tested): baseline 90 rides at 10% late and 10 at 50%; current 10 at 10% and 90 at 50%.
Late share goes from 14% to 46%; mix is 32 points and within is 0.

## The weekly replay

* Decision week t uses only data up to the end of week t.
* **Outcome**: next week's excess late pickups per zone, `late(t+1) - sum_c n(t+1,c) * r_ref(c)`,
  with reference rates `r_ref` from the 8 weeks ending with t, frozen at decision time.
* A pick is **material** when that excess is at least 25 late rides and at least 1 point of
  the zone's rides.
* The **final 12 evaluable weeks are a locked holdout**. The challenger's settings and the
  "frozen baseline" are chosen on the earlier weeks, then scored once on the holdout.
* Baselines: highest volume, highest late share, largest raw jump, last week's excess count,
  a seeded random five (seed 20251103), and the frozen baseline (the best of these on the
  development weeks).
* Challenger: the mix-held excess (within-cell change in late rate times this week's rides),
  shrunk towards zero by an empirical-Bayes factor, taken at a one-sided lower bound, kept only
  when that bound is at least 1 point, and allowed to assign fewer than five reviews.
* **5x** means five times the captured excess of the strongest credible baseline (random is
  not credible). The oracle ceiling, the best five in hindsight, is computed first: if the
  oracle is not five times the baseline, 5x is impossible and the report says so.

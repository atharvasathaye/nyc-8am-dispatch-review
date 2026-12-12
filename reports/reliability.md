# Late pickups: was it the places and hours, or the ride mix?

Generated from `reliability/reliability.json` by `python -m dispatch_review.reliability.report`. Late = more than 600 seconds from request to pickup (600 s exactly is on time). Ten minutes and five reviews a week are hypothetical operating rules for this exercise, not any company's policy.

## Coverage

- Pickup weeks 2025-11-03 to 2026-10-19 (51 complete Monday to Sunday weeks, 365 days), from the file months 2025-11, 2025-12, 2026-01, 2026-02, 2026-03, 2026-04, 2026-05, 2026-06, 2026-07, 2026-08, 2026-09, 2026-10.
- 254,812,640 raw records; 251,609,908 included (98.74%).

## Every record accounted for

Each record gets exactly one primary reason, checked in this order.

| Reason | Records | Share |
|---|---|---|
| duplicate | 5 | 0.000% |
| missing pickup | 0 | 0.000% |
| missing request | 0 | 0.000% |
| unknown zone | 13,587 | 0.005% |
| dst ambiguous | 2,530 | 0.001% |
| negative wait | 3,186,610 | 1.251% |
| included | 251,609,908 | 98.743% |


## City level: rises in the late share, split into mix and like-for-like

Weeks compared with the 8 weeks before. 7 of 43 weeks rose by 2 points or more.

| Week | Raw change | Ride mix | Like-for-like | Unmatched cells | Baseline-weighted |
|---|---|---|---|---|---|
| 2026-01-26 | +8.4 pts | -0.1 pts | +8.5 pts | -0.0 pts | +8.5 pts |
| 2026-02-23 | +4.3 pts | +0.3 pts | +4.0 pts | -0.0 pts | +4.0 pts |
| 2026-06-08 | +4.1 pts | +0.6 pts | +3.4 pts | -0.0 pts | +3.3 pts |
| 2026-06-01 | +3.2 pts | +0.3 pts | +2.9 pts | -0.0 pts | +2.8 pts |
| 2026-09-07 | +3.0 pts | -0.0 pts | +3.0 pts | -0.0 pts | +3.0 pts |
| 2026-09-14 | +2.2 pts | -0.2 pts | +2.3 pts | -0.0 pts | +2.3 pts |
| 2026-05-25 | +2.1 pts | +0.0 pts | +2.0 pts | -0.0 pts | +2.0 pts |


## Challenge this alert: the search for reversals

Rules fixed before the search: an alert is a zone-week whose raw late share rose 2+ points against its own 8 prior weeks, with at least 200 rides that week and 800 in the 8 baseline weeks. A reversal means the like-for-like change is zero or negative; an attenuation means it is less than half the raw change.

- Zone-weeks searched: 1,831 alerts among 10,896 eligible zone-weeks. Outcomes: survives 1805, attenuation 24, reversal 2.
- City days searched: 60 alert days among 309 days, each against its 8 prior same weekdays. Outcomes: survives 60.

Strongest reversal (exploratory, picked from 1,831 alerts): Brooklyn Navy Yard, week of 2026-05-04: raw +2.3 pts, ride mix +2.7 pts, like-for-like -0.5 pts.

## Sensitivity

| Variant | Rides | Late share | Like-for-like correlation with primary | Top-5 overlap with primary |
|---|---|---|---|---|
| primary | 245,479,494 | 9.81% | 1.000 | 100.0% |
| exclude waits > 120 min | 245,477,889 | 9.81% | 1.000 | 100.0% |
| exclude waits > 60 min | 245,465,087 | 9.80% | 0.999 | 99.5% |
| exclude clock-change hours | 245,417,175 | 9.81% | 1.000 | 99.5% |
| keep duplicates | 245,479,496 | 9.81% | 1.000 | 100.0% |


## Checks on the decomposition

- An independent SQL implementation matches the Python one on 11,132 zone-weeks (largest difference in the like-for-like term: 5.6e-17).
- Support rules, share of rides and of positive excess they keep:

| Support (week/baseline rides) | Eligible zone-weeks | Share of rides | Share of positive excess |
|---|---|---|---|
| 200/800 | 10,896 | 100.0% | 100.0% |
| 100/400 | 11,005 | 100.0% | 100.0% |
| 500/2000 | 10,686 | 100.0% | 99.9% |


- Percentiles from the binned histogram against exact values on random trip samples:

| Sample | Rides | p50 error (min) | p90 error (min) |
|---|---|---|---|
| 2026-03 | 107,719 | 0.04 | 0.04 |
| 2026-10 | 111,071 | 0.03 | 0.05 |


## Replay: the Monday five, week by week

42 decision weeks. Development 2025-12-29 to 2026-07-20; locked holdout 2026-07-27 to 2026-10-12 (final 12 weeks). Outcome: next week's late pickups above each cell's rate frozen at decision time, summed over the five zones picked.

- Ceiling first: on the holdout, the best possible five captured 1.47x what the strongest simple ranking (highest_volume) captured, so a 5x gain was not possible on this data.
- Chosen on development weeks: challenger(z=1.28,abstain=False,shrink=True); frozen baseline last_week_excess.
- Holdout: the chosen ranking captured 0.91x the strongest simple ranking (paired 90% interval of the ratio 0.69 to 1.14; better in 7 weeks, worse in 5).

| Method | Excess captured | Share of best possible | Share of positive excess covered | Precision@5 | Wasted picks | Unused slots | Turnover |
|---|---|---|---|---|---|---|---|
| oracle | 127,897 | 100.0% | 47.4% | 83.3% | 10 | 0 | 68.3% |
| highest_volume | 87,193 | 68.2% | 30.3% | 36.7% | 38 | 0 | 15.0% |
| challenger(z=1.28,abstain=False,shrink=True) | 79,452 | 62.1% | 26.4% | 38.3% | 37 | 0 | 68.3% |
| last_week_excess | 79,452 | 62.1% | 26.4% | 38.3% | 37 | 0 | 68.3% |
| challenger(z=0.0,abstain=False,shrink=False) | 79,452 | 62.1% | 26.4% | 38.3% | 37 | 0 | 68.3% |
| challenger(z=0.0,abstain=False,shrink=True) | 79,452 | 62.1% | 26.4% | 38.3% | 37 | 0 | 68.3% |
| challenger(z=0.0,abstain=True,shrink=False) | 79,027 | 61.8% | 25.8% | 40.6% | 35 | 2 | 72.2% |
| challenger(z=0.0,abstain=True,shrink=True) | 79,027 | 61.8% | 25.8% | 40.6% | 35 | 2 | 72.2% |
| challenger(z=1.28,abstain=False,shrink=False) | 78,144 | 61.1% | 26.1% | 36.7% | 38 | 0 | 70.0% |
| challenger(z=1.28,abstain=True,shrink=True) | 69,226 | 54.1% | 24.2% | 43.2% | 28 | 9 | 75.4% |
| challenger(z=1.28,abstain=True,shrink=False) | 68,952 | 53.9% | 24.8% | 40.0% | 34 | 4 | 78.9% |
| largest_raw_jump | 48,180 | 37.7% | 21.7% | 45.0% | 33 | 0 | 83.3% |
| highest_late_share | 38,787 | 30.3% | 20.7% | 25.0% | 45 | 0 | 13.3% |
| random | 10,849 | 8.5% | 2.1% | 26.7% | 44 | 0 | 96.7% |


## Second round: forecasting rankings

14 rankings that forecast next week's extra late rides from each zone's history (smoothed past excess, shrinkage toward the city-wide trend, blends of last week's excess with that trend, and walk-forward ridge, LightGBM and LightGBM ranking models refitted each week on earlier weeks only). The one carried forward was chosen on development weeks only. The round-one holdout results had been seen before this round was built, so the holdout is no longer blind for it.

- Chosen on development weeks: blend_a1, 1.02x last week's excess and 1.05x highest volume there.
- Holdout: 0.79x the strongest simple ranking (highest_volume; paired 90% interval 0.49 to 1.05) and 0.86x last week's excess (interval 0.67 to 0.99). The gain on development weeks did not hold.
- Ceiling for comparison: the best possible five captured 1.47x the strongest simple ranking on the holdout.

| Method | Excess captured | Share of best possible |
|---|---|---|
| oracle | 127,897 | 100.0% |
| highest_volume | 87,193 | 68.2% |
| ridge | 86,148 | 67.4% |
| eff_ridge | 84,472 | 66.0% |
| lgbm | 79,588 | 62.2% |
| shrink_to_city | 79,452 | 62.1% |
| last_week_excess | 79,452 | 62.1% |
| ewm_excess_h1 | 78,892 | 61.7% |
| blend_a0.5 | 78,189 | 61.1% |
| eff_lgbm | 76,323 | 59.7% |
| blend_a1 | 68,450 | 53.5% |
| blend_a2 | 67,551 | 52.8% |
| ewm_excess_h2 | 63,620 | 49.7% |
| past_target_ewm | 63,620 | 49.7% |
| ewm_excess_h4 | 58,573 | 45.8% |
| ranker | 57,426 | 44.9% |
| lgbm_huber | 31,272 | 24.5% |


The holdout rows other than the chosen method are shown for completeness; picking from them now would be choosing on the holdout.


## Limitations

- Trip records hold completed trips only: no cancelled or unfulfilled requests, no driver supply, no cause.
- Pickup weeks are assigned by pickup time; a trip requested late Sunday and picked up Monday counts in Monday's week.
- The zone-week reversal search is exploratory: the strongest of many comparisons will look stronger than it is.
- The replay counts late pickups above a frozen reference; it cannot show what an investigation would have fixed.

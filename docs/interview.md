# Interview notes

Every number here is in `docs/claims.md`. The ten minute rule and five reviews a week are
assumptions made for the project, not any company's policy.

## 30-second pitch

At 8 AM Monday an operations lead sees that more rides waited over ten minutes for pickup last
week. Before sending anyone to investigate, they need to know whether places actually got worse
or the mix of rides just shifted. I built that check on a year of NYC ride-hail trips, 254.8
million records: it splits each rise into ride mix and like-for-like change, ranks where five
reviews should go, and replays past Mondays to see whether the ranking would have helped. The
honest answer was that it didn't beat a simple rule, and the project says so.

## 2-minute explanation

- **Data.** Twelve months of TLC High Volume FHV trips, November 2025 to October 2026. Downloads
  run in GitHub Actions; only aggregates are committed. Every record gets one primary reason in a
  reconciliation waterfall: 251.6 million included, 3.19 million excluded because the pickup came
  before the request.
- **Metric.** Late means more than 600 seconds from request to pickup; exactly 600 is on time. The
  late share is always a ratio of sums.
- **Split.** For each zone and week against its 8 prior weeks, an exact two-factor split by time
  band and provider gives a mix part, a like-for-like part and a residual for cells with no
  baseline. A second implementation in SQL agrees to 5.6e-17.
- **Challenge the alert.** Rules fixed first: a rise of 2+ points is an alert. Of 1,831 alerts, 2
  reversed and 24 shrank by half or more once the mix was held constant. That's exploratory, and
  mostly the mix didn't matter.
- **Replay.** Each past Monday, each method picks five zones using only data available then; the
  outcome is next week's extra late rides against rates frozen at decision time. The final 12
  weeks were locked. The hindsight ceiling was only 1.47x the best simple rule, so a 5x gain was
  impossible. My mix-adjusted ranking captured 0.91x of the strongest simple rule, with a 90%
  interval of 0.69x to 1.14x. So the recommendation is to hold and keep the simple rule, and use
  the split as a check on each pick.
- **Delivery.** Streamlit pages (Monday, challenge, replay with a reveal button, data trust,
  what-if), a one-page brief, a Power BI kit, and an assistant whose every number must match the
  published tables (53 versioned evals, 5 of 5 planted wrong numbers caught).

## Ten hard questions

1. **Your model lost to "highest volume". Why should anyone care?** Because the project measured
   that instead of assuming the opposite. The result tells an ops team not to pay for complexity
   here, and the ceiling of 1.47x shows no ranking could have done dramatically better with this data.
2. **Isn't "highest volume" just picking big zones?** Yes, and capture rewards volume because big
   zones have big swings. Precision and wasted reviews were close across methods, which is why
   I recommended holding rather than switching to it.
3. **Why 8 baseline weeks?** A predeclared choice that balances seasonality and noise; daily
   checks use the 8 prior same weekdays. Support rules were varied (100/400, 200/800, 500/2000)
   and keep over 99.9% of rides and positive excess in each case.
4. **Two reversals out of 1,831. Aren't those just noise?** Possibly. That's why each is labelled
   exploratory with the search count. The useful finding is the opposite: 1,805 alerts survived.
5. **How do you know the split is right?** Unit fixtures with known answers (14% to 46% with a
   32-point mix effect and zero within), a pure-deterioration case, a new-provider residual case,
   and an independent SQL implementation compared on every zone-week.
6. **How did you prevent leakage in the replay?** Decisions use weeks up to the decision week;
   reference rates are frozen then; a test checks that changing future data never changes a pick;
   the holdout was scored once.
7. **What about trips with negative waits?** 1.25% of records. They are excluded with their own
   reason, not set to zero, and the sensitivity table shows results don't move.
8. **Why not percentiles?** Late share is additive, so it decomposes exactly. Where percentiles
   appear they come from 31-bin histograms, measured against exact values: largest error 0.05 minutes.
9. **What would make the ranking useful?** Data the trip records don't have: cancellations, driver
   supply, dispatch logs. Without them the next week's excess is close to unpredictable beyond volume.
10. **What does the AI assistant actually do?** It answers only through eight allowlisted
    functions over published results, cites source IDs, and every number it shows must match an
    evidence value. Drafts that fail fall back to a template. It refuses questions the data can't
    answer, like causes or driver pay.

## 5-minute live exercise

Open the app on the offline sample (`python -m dispatch_review.cli demo --serve`).

1. Monday page: read the split for the latest week and say whether the city alert is mix or like-for-like.
2. Challenge page: pick the synthetic teaching case, toggle "Hold the ride mix constant" and explain
   why a 32-point rise becomes zero.
3. Replay page: move the as-of week, predict which picks will pay off, press "Reveal next week".
4. Data trust page: check that the waterfall adds up to the raw record count.

# Resume and outreach drafts

Drafts only. Nothing here is posted or sent. Every number is in `docs/claims.md`.

## Business intelligence analyst

- Built a dbt and DuckDB pipeline and Streamlit dashboard over 254.8M NYC ride-hail trips that
  splits weekly late-pickup changes into ride mix and like-for-like change, cross-checked to 5.6e-17
  by an independent SQL implementation.
- Delivered a Power BI kit (star-schema CSVs, relationships, DAX ratio-of-sums measures) and a
  one-page ops brief, with every published figure traced to a generated claims ledger.

## Operations analyst

- Designed a Monday review that ranks where five investigations should go; replayed 42 past weeks
  with a locked 12-week holdout and found no ranking credibly beat a simple rule (0.91x, 90%
  interval 0.69x to 1.14x), so recommended keeping the simple rule.
- Searched 1,831 late-pickup alerts with rules fixed in advance; only 2 reversed once ride mix was
  held constant, showing most rises were real changes rather than mix.

## Business systems analyst

- Wrote 5 user stories with a traceability matrix to code and tests, a metric contract, and fault
  fixtures for 10 data failures (duplicate keys, missing months, timestamp inversions, leakage).
- Built a bounded AI assistant over the published results: allowlisted functions, source IDs on
  every answer, 53 versioned evals, and 5 of 5 planted unsupported numbers blocked.

## LinkedIn post (draft)

Last week more NYC ride-hail pickups took over 10 minutes. Did places get worse, or did the mix of
rides change?

I built a Monday-morning check on a year of public TLC trip records (254.8M trips). It splits each
rise into ride mix and like-for-like change, then ranks where five investigations should go.

Then I replayed 42 past Mondays and locked the last 12 weeks. My mix-adjusted ranking didn't beat
a simple rule: 0.91x, with an interval from 0.69x to 1.14x. Even perfect hindsight was only 1.47x
better than the simple rule, so the honest recommendation is to keep the simple rule and use the
split as a check.

The 10-minute line and five-review limit are assumptions for the exercise.

Code, tests and the data trail: [repository link once public]

## Outreach note (under 300 characters)

Hi [name], I built an analysis of NYC ride-hail pickup delays that separates ride-mix shifts from
real slowdowns and tests whether ranking them beats a simple rule (it didn't). I'd value your
view on how your team prioritises reviews.

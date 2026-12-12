# Three review passes

Each pass read the real-data results (`reports/reliability.md`, the app and the one-page brief)
from one point of view. Findings are listed with what changed because of them. Numbers come
from `docs/claims.md`.

## 1. Operations manager

| Finding | Change |
|---|---|
| The brief recommended the strongest simple ranking (highest volume) but its table listed the mix-adjusted picks. A manager would act on the table, not the sentence. | The brief, the Monday page and the assistant now show the ranking the decision recommends (`brief.recommended`). |
| Highest volume picks the same big zones every week, including zones that got better (one pick had a like-for-like change of -2.0 points). Reviews spent on improving zones are wasted. | The decision no longer picks the strongest baseline unless it wins credibly; with no credible winner it keeps the rule frozen on development weeks, last week's extra late rides. |
| The Monday page said "no investigation" for the latest week. The replay cannot score that week, so it had no picks. | Picks for any week are computed with the same function and seed as the replay; they match the replay on every scored week. |
| Turnover of about 70% means most of the list changes weekly. | Shown in the replay table; the what-if page counts reviews and material findings per week so the team can size the work. |

## 2. Data engineer

| Finding | Change |
|---|---|
| The SQL cross-check compared 11,132 zone-weeks against 11,217 in Python. | All 85 unmatched rows have no cells in both periods, which the SQL excludes by design; the check now reports them and fails on any unexplained row (0). |
| A duplicated zone key or a missing middle month would silently distort the analysis. | Both are refused with a clear error; fault fixtures in `tests/test_faults_reliability.py`. |
| 3,186,610 trips (1.25%) have a pickup before the request. | Each is a counted primary exclusion in the reconciliation waterfall, never a zero wait. |
| A full rebuild of the data branch failed to push because it created unrelated history. | The workflow now empties the snapshot folder and commits on top. |
| The assistant's "number 2" was rejected as an unsupported number on real data, and "LaGuardia" was not found. | Rank numbers are now evidence values; a zone is found by a distinctive first word when only one zone starts with it. Both have tests. |

## 3. Statistician

| Finding | Change |
|---|---|
| The 5x target cannot be met: with hindsight, the best possible five captured only 1.47x what the strongest simple ranking did on the holdout. | The ceiling is computed first and reported next to every comparison. |
| The holdout ratio of 0.91x has a paired 90% interval of 0.69x to 1.14x over 12 weeks. That is no evidence either way. | The decision says "hold" and keeps the simpler rule; it does not claim a win or a loss. |
| "Strongest credible baseline" is chosen on the holdout itself, which flatters the baseline. | Kept, because it makes the comparison harder for the challenger. The recommendation uses the baseline frozen on development weeks. |
| 2 reversals among 1,831 alerts is what a search of that size can produce by chance. | Every reversal is labelled exploratory with the number of comparisons searched. |
| The capture metric rewards volume: big zones have large absolute excess in both directions. | Precision@5 and wasted reviews are reported beside capture; they show no clear winner either. |
| Histogram percentiles are approximations. | Measured against exact values on trip samples: largest error 0.05 minutes. |

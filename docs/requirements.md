# Requirements

Five user stories, each traced to the code that delivers it and the test that checks it.
"Operations lead" is a hypothetical reader; the ten minute rule and five reviews a week are
project assumptions, not any company's policy.

| ID | User story | Acceptance check | Delivered by | Tested by |
|---|---|---|---|---|
| US1 | As an operations lead, at 8 AM Monday I want to know whether last week's late-pickup share rose because places got worse or because the ride mix changed, so I don't chase a mix effect. | The Monday page shows raw change, mix part, within part and residual, and they add up to the raw change. | `reliability/decompose.py`, `app/reliability_pages.py` (monday) | `test_decomposition.py`, `test_reliability_app.py` |
| US2 | As an operations lead, I want the five zones to review this week, ranked by how many extra late rides they caused, with a reason to hold when the evidence is weak. | Five or fewer picks, each with excess rides and a lower bound; abstains when nothing clears the material effect. | `reliability/weekly.py`, `reliability/replay.py`, `reliability/brief.py` | `test_replay.py` |
| US3 | As an analyst, I want to challenge a city alert by holding the ride mix constant, and see the strongest reversal found and how many comparisons were searched. | The challenge page lists reversal, attenuation and a teaching case; the search count is shown. | `reliability/challenge.py`, `app/reliability_pages.py` (challenge) | `test_reliability_app.py` |
| US4 | As a data engineer, I want every ride accounted for, so excluded rides have one stated reason and a rerun of a month gives the same totals. | The reconciliation waterfall sums to raw records; a month rerun matches the published aggregates. | `int_trips__pickup_cohort.sql`, `reliability/data.py`, `reliability/rerun.py` | `test_pickup_cohort.py`, `test_cli_rerun.py`, `test_faults_reliability.py` |
| US5 | As a manager without SQL, I want to ask plain questions and get answers whose numbers are all backed by the published tables. | Every number in an answer matches an evidence value; answers name their sources; out-of-scope questions are refused. | `reliability/assistant.py`, `evals/assistant_v1.json` | `test_assistant.py` |

## Non-functional

- Offline demo from a clean clone: `python -m dispatch_review.cli demo` (synthetic data, no network).
- Paths with spaces work on Windows and Linux (`test_cli_rerun.py`).
- No raw trip records in git; the source ledger records hashes (`docs/source_ledger.md`).
- Suppress any cell with fewer than 30 rides.

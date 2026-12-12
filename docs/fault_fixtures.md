# Fault fixtures

Each fault from the project brief is planted on purpose in a test. A fault is either refused
(the run stops and says why) or shown not to change the result. Run all of them with
`python -m pytest tests/test_faults_reliability.py tests/test_pickup_cohort.py tests/test_replay.py tests/test_assistant.py`.

| Fault | What happens | Test |
|---|---|---|
| Duplicated zone key in the lookup | Refused: a repeated LocationID would multiply rides when joined | `test_faults_reliability.py::test_duplicated_zone_key_is_refused` |
| Request after pickup (inversion) | Counted as the primary exclusion `negative_wait`; never an included ride; the reconciliation still sums to raw records | `test_faults_reliability.py::test_request_pickup_inversion_is_excluded_not_counted` |
| Missing month in the middle | Refused: a gap would read as a month with no rides and drag baselines | `test_faults_reliability.py::test_missing_month_is_refused` |
| Missing month at the edge | Accepted: the window just ends earlier | `test_faults_reliability.py::test_missing_edge_month_only_shortens_the_window` |
| Renamed column in a monthly file | Refused by the schema contract | `test_contract_and_ingest.py::test_contract_rejects_renamed_column` |
| Wait of exactly 600 seconds | On time; 601 seconds is late | `test_pickup_cohort.py::test_exact_threshold_600_is_on_time_601_is_late` |
| Provider missing in the baseline | Its rides go to the residual, not to "got worse" | `test_decomposition.py::test_new_provider_goes_to_residual`, `test_faults_reliability.py::test_new_provider_lands_in_the_residual_not_in_within` |
| Join inflation | Weekly cells hold exactly the included rides; the zone join keeps the row count | `test_faults_reliability.py::test_no_join_inflation_between_cohort_and_cells` |
| Future data leaking into a decision | Picks for week W use only weeks before W | `test_replay.py::test_decision_ignores_future_weeks`, `test_reliability_app.py::test_monday_never_uses_future_weeks` |
| Average of averages | Shares are total late / total rides | `test_faults_reliability.py::test_ratio_of_sums_not_average_of_averages` |
| Number the assistant can't back up | The draft is dropped and the template answer is shown; 5 planted fabricated numbers are all caught | `test_assistant.py` (adversarial evals and the fake-client tests) |

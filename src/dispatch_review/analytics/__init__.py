"""Analysis layer: detection, model comparison, injection tests, sensitivity and scenarios.

Everything here reads the dbt marts and re-implements the production problem detector in
pandas so experiments (injected anomalies, threshold changes, alternative models) can run
without rebuilding the warehouse. `tests/test_analytics_parity.py` checks that the pandas
detector reproduces the dbt reporting model exactly.
"""

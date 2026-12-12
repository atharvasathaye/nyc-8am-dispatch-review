"""Late-pickup reliability: the metric contract, the mix/within decomposition, weekly alert
candidates, the five-investigation replay and "Challenge this alert".

Everything here reads the pickup-cohort aggregate (dbt model int_trips__pickup_cohort),
never trip-level data, so it runs from the committed snapshot in seconds."""

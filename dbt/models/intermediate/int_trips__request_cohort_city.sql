{{ config(
    materialized = 'table' if var('use_snapshot') else 'incremental',
    incremental_strategy = 'delete+insert',
    unique_key = 'source_month',
    on_schema_change = 'fail'
) }}
-- City-wide late share by REQUEST hour, with the same inclusion rules as the pickup cohort.
-- Kept only to show how the two cohort choices differ (docs/metric_contract.md, "Cohorts").
{% if var('use_snapshot') %}
select * from {{ source('snapshot', 'request_cohort_city') }}
{% else %}
select
    source_month,
    date_trunc('hour', request_at)                                           as request_hour,
    license_num,
    count(*)                                                                 as n_included,
    count(*) filter (where wait_s > 600)                                     as n_late
from {{ ref('int_trips__validated') }}
where not is_duplicate and pickup_at is not null and request_at is not null
  and not is_unknown_zone and not is_dst_ambiguous and wait_s >= 0
group by all
{% endif %}

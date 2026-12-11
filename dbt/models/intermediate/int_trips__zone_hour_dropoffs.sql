{{ config(
    materialized = 'table' if var('use_snapshot') else 'incremental',
    incremental_strategy = 'delete+insert',
    unique_key = 'source_month'
) }}
-- Dropoffs per zone-hour: every dropoff frees a driver in that zone, so dropoffs in the
-- previous hour are a (rough) local supply proxy.
{% if var('use_snapshot') %}
select * from {{ source('snapshot', 'zone_hour_dropoffs') }}
{% else %}
select
    source_month,
    date_trunc('hour', dropoff_at) as dropoff_hour,
    do_location_id,
    license_num,
    count(*)                       as n_dropoffs
from {{ ref('int_trips__validated') }}
where not is_duplicate and dropoff_at is not null
group by all
{% endif %}

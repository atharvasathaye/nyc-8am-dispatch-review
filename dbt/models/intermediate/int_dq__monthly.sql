{{ config(
    materialized = 'table' if var('use_snapshot') else 'incremental',
    incremental_strategy = 'delete+insert',
    unique_key = 'source_month'
) }}
-- Month x company data-quality profile. Feeds dq tests and the methodology docs.
{% if var('use_snapshot') %}
select * from {{ source('snapshot', 'dq_monthly') }}
{% else %}
select
    source_month,
    license_num,
    count(*)                                                     as n_rows,
    count(*) filter (where is_duplicate)                         as n_duplicate,
    count(*) filter (where request_at is null)                   as n_missing_request,
    count(*) filter (where pickup_at is null)                    as n_missing_pickup,
    count(*) filter (where on_scene_at is null)                  as n_missing_on_scene,
    count(*) filter (where is_negative_wait)                     as n_negative_wait,
    count(*) filter (where is_over_max_wait)                     as n_over_max_wait,
    count(*) filter (where wait_s > 30 * 60)                     as n_wait_over_30m,
    count(*) filter (where wait_s > 45 * 60)                     as n_wait_over_45m,
    count(*) filter (where wait_s > 60 * 60)                     as n_wait_over_60m,
    count(*) filter (where wait_s > 120 * 60)                    as n_wait_over_120m,
    count(*) filter (where is_dst_corrected)                     as n_dst_corrected,
    count(*) filter (where is_dst_ambiguous)                     as n_dst_ambiguous,
    count(*) filter (where is_unknown_zone)                      as n_unknown_zone,
    count(*) filter (where is_out_of_month)                      as n_out_of_month,
    count(*) filter (where is_dropoff_not_after_pickup)          as n_dropoff_not_after_pickup,
    count(*) filter (where trip_miles <= 0)                      as n_zero_miles,
    count(*) filter (where is_valid_wait)                        as n_valid_wait,
    count(*) filter (where on_scene_at is not null
                     and not (on_scene_at between request_at and pickup_at)) as n_on_scene_out_of_order,
    min(request_at)                                              as min_request_at,
    max(request_at)                                              as max_request_at,
    min(pickup_at)                                               as min_pickup_at,
    max(pickup_at)                                               as max_pickup_at,
    approx_quantile(wait_s / 60.0, 0.5) filter (where wait_s >= 0)  as raw_wait_p50_min,
    approx_quantile(wait_s / 60.0, 0.9) filter (where wait_s >= 0)  as raw_wait_p90_min,
    approx_quantile(wait_s / 60.0, 0.99) filter (where wait_s >= 0) as raw_wait_p99_min,
    approx_quantile(wait_s / 60.0, 0.999) filter (where wait_s >= 0) as raw_wait_p999_min
from {{ ref('int_trips__validated') }}
group by all
{% endif %}

{{ config(
    materialized = 'table' if var('use_snapshot') else 'incremental',
    incremental_strategy = 'delete+insert',
    unique_key = 'source_month',
    on_schema_change = 'fail'
) }}
-- The heavy aggregation: trips -> pickup zone x request hour x company x WAV request.
-- Incremental by source file month (delete+insert), so a republished or corrected month
-- is reprocessed without touching the others. Grain includes source_month because a trip
-- requested at 23:58 on the last day of a month can sit in the next month's file.
{% if var('use_snapshot') %}
select * from {{ source('snapshot', 'zone_hour_pickups') }}
{% else %}
select
    source_month,
    date_trunc('hour', request_at)                                  as request_hour,
    pu_location_id,
    license_num,
    is_wav_request,
    count(*)                                                        as n_requests,
    count(*) filter (where is_valid_wait)                           as n_valid_wait,
    sum(wait_s) filter (where is_valid_wait)                        as sum_wait_s,
    sum((wait_s / 60.0) * (wait_s / 60.0)) filter (where is_valid_wait) as sum_wait_sq_min,
    count(*) filter (where is_valid_wait
                     and wait_s > {{ var('long_wait_minutes') }} * 60) as n_long_wait,
    count(*) filter (where is_negative_wait)                        as n_negative_wait,
    count(*) filter (where is_over_max_wait)                        as n_over_max_wait,
    -- waits just past the validity cutoff, kept so the cutoff can be stress-tested on the snapshot
    count(*) filter (where {{ tail_wait_filter() }})                as n_tail_wait,
    sum(wait_s) filter (where {{ tail_wait_filter() }})             as sum_tail_wait_s,
    sum((wait_s / 60.0) * (wait_s / 60.0)) filter (where {{ tail_wait_filter() }}) as sum_tail_wait_sq_min,
    count(*) filter (where is_dst_ambiguous)                        as n_dst_ambiguous,
    count(*) filter (where is_valid_wait and dispatch_s is not null) as n_on_scene,
    sum(dispatch_s) filter (where is_valid_wait)                    as sum_dispatch_s,
    sum(boarding_s) filter (where is_valid_wait)                    as sum_boarding_s,
    sum(trip_miles)                                                 as sum_trip_miles,
    sum(trip_time_s)                                                as sum_trip_time_s,
    sum(base_passenger_fare)                                        as sum_base_fare,
    sum(driver_pay)                                                 as sum_driver_pay,
    count(*) filter (where is_shared_request)                       as n_shared_request,
    count(*) filter (where is_wav_match)                            as n_wav_match,
    count(*) filter (where is_access_a_ride)                        as n_access_a_ride,
    count(*) filter (where airport_fee > 0)                         as n_airport_fee,
    {{ wait_histogram_columns('(wait_s / 60.0)', 'is_valid_wait') }}
from {{ ref('int_trips__validated') }}
where not is_duplicate and request_at is not null
group by all
{% endif %}

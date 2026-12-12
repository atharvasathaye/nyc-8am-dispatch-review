-- Core fact: one row per request hour x pickup zone x company x WAV-request flag.
-- Every measure is a sum or count, so it rolls up safely in BI tools.
-- Only request dates inside the loaded months (see the coverage_bounds macro).
with bounds as (
    {{ coverage_bounds() }}
),
pickups as (
    select
        request_hour, pu_location_id, license_num, is_wav_request,
        sum(n_requests) as n_requests, sum(n_valid_wait) as n_valid_wait,
        sum(sum_wait_s) as sum_wait_s, sum(sum_wait_sq_min) as sum_wait_sq_min,
        sum(n_long_wait) as n_long_wait, sum(n_negative_wait) as n_negative_wait,
        sum(n_over_max_wait) as n_over_max_wait,
        sum(n_tail_wait) as n_tail_wait, sum(sum_tail_wait_s) as sum_tail_wait_s,
        sum(sum_tail_wait_sq_min) as sum_tail_wait_sq_min, sum(n_dst_ambiguous) as n_dst_ambiguous,
        sum(n_on_scene) as n_on_scene, sum(sum_dispatch_s) as sum_dispatch_s,
        sum(sum_boarding_s) as sum_boarding_s, sum(sum_trip_miles) as sum_trip_miles,
        sum(sum_trip_time_s) as sum_trip_time_s, sum(sum_base_fare) as sum_base_fare,
        sum(sum_driver_pay) as sum_driver_pay, sum(n_shared_request) as n_shared_request,
        sum(n_wav_match) as n_wav_match, sum(n_access_a_ride) as n_access_a_ride,
        sum(n_airport_fee) as n_airport_fee,
        {{ sum_histogram_columns() }}
    from {{ ref('int_trips__zone_hour') }}
    where cast(request_hour as date) between (select d0 from bounds) and (select d1 from bounds)
    group by all
)
select
    {{ dbt_utils_surrogate(['p.request_hour', 'p.pu_location_id', 'p.license_num', 'p.is_wav_request']) }} as zone_hour_key,
    p.request_hour,
    cast(p.request_hour as date)                 as request_date,
    hour(p.request_hour)                         as hour_of_day,
    p.pu_location_id                             as location_id,
    p.license_num,
    p.is_wav_request,
    p.* exclude (request_hour, pu_location_id, license_num, is_wav_request)
from pickups p

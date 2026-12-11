-- Analytical grain for the morning review: date x pickup zone x daypart, all companies.
with zh as (
    select f.*, h.daypart
    from {{ ref('fct_zone_hour') }} f
    join {{ ref('dim_hour') }} h using (hour_of_day)
),
agg as (
    select
        request_date, location_id, daypart,
        sum(n_requests)                                         as n_requests,
        sum(n_valid_wait)                                       as n_valid_wait,
        sum(sum_wait_s)                                         as sum_wait_s,
        sum(sum_wait_sq_min)                                    as sum_wait_sq_min,
        sum(n_long_wait)                                        as n_long_wait,
        sum(n_negative_wait + n_over_max_wait + n_dst_ambiguous) as n_excluded_wait,
        sum(n_on_scene)                                         as n_on_scene,
        sum(sum_dispatch_s)                                     as sum_dispatch_s,
        sum(sum_boarding_s)                                     as sum_boarding_s,
        sum(n_requests) filter (where license_num = 'HV0003')   as n_requests_uber,
        sum(n_requests) filter (where license_num = 'HV0005')   as n_requests_lyft,
        sum(n_requests) filter (where is_wav_request)           as n_requests_wav,
        sum(n_airport_fee)                                      as n_airport_fee,
        sum(sum_trip_miles)                                     as sum_trip_miles,
        sum(sum_base_fare)                                      as sum_base_fare,
        count(distinct hour_of_day)                             as n_active_hours,
        {{ sum_histogram_columns() }}
    from zh
    group by all
),
quant as (
    {{ histogram_quantiles('agg', ['request_date', 'location_id', 'daypart']) }}
),
supply as (
    -- dropoffs in the hour before each hour of the daypart
    select cast(d.dropoff_hour + interval 1 hour as date) as request_date,
           d.location_id, h.daypart, sum(d.n_dropoffs) as n_dropoffs_prev_hour
    from {{ ref('fct_zone_hour_dropoffs') }} d
    join {{ ref('dim_hour') }} h on h.hour_of_day = hour(d.dropoff_hour + interval 1 hour)
    group by all
),
weather as (
    select cast(w.weather_hour_local as date) as request_date, h.daypart,
           sum(w.precipitation_mm) as precip_mm, max(w.precipitation_mm) as max_hourly_precip_mm,
           sum(w.snowfall_cm) as snowfall_cm, avg(w.temperature_c) as avg_temp_c,
           count(*) filter (where w.is_wet_hour) as n_wet_hours
    from {{ ref('fct_weather_hourly') }} w
    join {{ ref('dim_hour') }} h on h.hour_of_day = hour(w.weather_hour_local)
    group by all
)
select
    {{ dbt_utils_surrogate(['a.request_date', 'a.location_id', 'a.daypart']) }} as zone_daypart_key,
    a.request_date,
    a.location_id,
    a.daypart,
    d.day_of_week,
    d.is_weekend,
    d.is_holiday,
    d.day_type,
    a.n_requests,
    a.n_valid_wait,
    a.sum_wait_s / nullif(a.n_valid_wait, 0) / 60.0                       as wait_mean_min,
    sqrt(greatest(a.sum_wait_sq_min / nullif(a.n_valid_wait, 0)
         - power(a.sum_wait_s / nullif(a.n_valid_wait, 0) / 60.0, 2), 0)) as wait_sd_min,
    q.wait_p50_min,
    q.wait_p90_min,
    a.n_long_wait,
    a.n_long_wait / nullif(a.n_valid_wait, 0)                             as long_wait_share,
    a.n_excluded_wait,
    a.n_on_scene,
    a.sum_dispatch_s / nullif(a.n_on_scene, 0) / 60.0                     as dispatch_mean_min,
    a.sum_boarding_s / nullif(a.n_on_scene, 0) / 60.0                     as boarding_mean_min,
    a.n_requests_uber,
    a.n_requests_lyft,
    a.n_requests_wav,
    a.n_airport_fee,
    a.sum_base_fare / nullif(a.sum_trip_miles, 0)                         as fare_per_mile,
    a.n_active_hours,
    coalesce(s.n_dropoffs_prev_hour, 0)                                   as n_dropoffs_prev_hour,
    coalesce(s.n_dropoffs_prev_hour, 0) / nullif(a.n_requests, 0)         as supply_ratio,
    w.precip_mm, w.max_hourly_precip_mm, w.snowfall_cm, w.avg_temp_c, w.n_wet_hours,
    a.sum_wait_s, a.sum_wait_sq_min, a.sum_dispatch_s, a.sum_boarding_s,
    a.sum_base_fare, a.sum_trip_miles
from agg a
join quant q using (request_date, location_id, daypart)
left join {{ ref('dim_date') }} d on d.date_day = a.request_date
left join supply s using (request_date, location_id, daypart)
left join weather w using (request_date, daypart)

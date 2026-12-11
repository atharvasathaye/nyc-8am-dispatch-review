-- City-wide KPIs per day and daypart (executive overview).
with base as (
    select request_date, daypart,
           sum(n_requests) as n_requests, sum(n_valid_wait) as n_valid_wait,
           sum(sum_wait_s) as sum_wait_s, sum(n_long_wait) as n_long_wait,
           sum(n_excluded_wait) as n_excluded_wait, sum(n_on_scene) as n_on_scene,
           sum(sum_dispatch_s) as sum_dispatch_s, sum(sum_boarding_s) as sum_boarding_s,
           sum(n_requests_uber) as n_requests_uber, sum(n_requests_lyft) as n_requests_lyft
    from {{ ref('fct_zone_daypart_daily') }}
    group by all
),
flags as (
    select request_date, daypart, count(*) filter (where is_flagged) as n_flagged_cells,
           sum(excess_rider_minutes) filter (where is_flagged) as flagged_excess_rider_minutes
    from {{ ref('rpt_zone_daypart_problems') }}
    group by all
)
select
    b.request_date, b.daypart, d.day_type, d.is_holiday, d.holiday_name,
    b.n_requests, b.n_valid_wait,
    b.sum_wait_s / nullif(b.n_valid_wait, 0) / 60.0       as wait_mean_min,
    b.n_long_wait / nullif(b.n_valid_wait, 0)              as long_wait_share,
    b.n_excluded_wait / nullif(b.n_requests, 0)            as excluded_share,
    b.sum_dispatch_s / nullif(b.n_on_scene, 0) / 60.0      as dispatch_mean_min,
    b.sum_boarding_s / nullif(b.n_on_scene, 0) / 60.0      as boarding_mean_min,
    b.n_requests_uber / nullif(b.n_requests, 0)            as uber_share,
    coalesce(f.n_flagged_cells, 0)                         as n_flagged_cells,
    coalesce(f.flagged_excess_rider_minutes, 0)            as flagged_excess_rider_minutes
from base b
left join flags f using (request_date, daypart)
left join {{ ref('dim_date') }} d on d.date_day = b.request_date

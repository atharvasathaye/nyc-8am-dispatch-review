-- Histogram quantiles must sit inside the valid wait range and in order.
-- (The lower bound was added after the agent surfaced a negative median: see engineering log #8.)
select * from {{ ref('fct_zone_daypart_daily') }}
where wait_p50_min < 0 or wait_p90_min < 0
   or wait_p50_min > wait_p90_min + 1e-9
   or wait_p90_min > {{ var('max_valid_wait_minutes') }} + 1e-9

select * from {{ ref('fct_zone_daypart_daily') }}
where wait_p50_min > wait_p90_min + 1e-9 or wait_p90_min > {{ var('max_valid_wait_minutes') }} + 1e-9

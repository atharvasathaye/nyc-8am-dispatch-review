-- Every date x zone x daypart compared with its own recent history (same weekday, previous
-- N weeks). The change in average wait is split into:
--   mix effect         = expected wait under today's hour/company/WAV mix at baseline rates
--                        minus the baseline average (composition, not performance)
--   performance effect = actual average minus that mix-adjusted expectation
{% set w = var('baseline_weeks') * 7 %}
with cell as (
    select * from {{ ref('fct_zone_daypart_daily') }}
),

cell_base as (
    select
        cell.*,
        sum(n_valid_wait) over w_base          as base_n_valid,
        sum(sum_wait_s) over w_base            as base_sum_wait_s,
        sum(sum_wait_sq_min) over w_base       as base_sum_wait_sq_min,
        sum(n_long_wait) over w_base           as base_n_long,
        sum(n_requests) over w_base            as base_n_requests,
        count(*) over w_base                   as base_n_days,
        sum(n_on_scene) over w_base            as base_n_on_scene,
        sum(sum_dispatch_s) over w_base        as base_sum_dispatch_s,
        sum(sum_boarding_s) over w_base        as base_sum_boarding_s,
        sum(n_dropoffs_prev_hour) over w_base  as base_n_dropoffs,
        sum(sum_base_fare) over w_base         as base_sum_fare,
        sum(sum_trip_miles) over w_base        as base_sum_miles
    from cell
    window w_base as (
        partition by location_id, daypart, day_of_week
        order by request_date
        range between interval {{ w }} days preceding and interval 1 day preceding
    )
),

-- component level: hour of day x company x WAV request, same weekday baseline
k_today as (
    select f.request_date, f.location_id, h.daypart, f.hour_of_day, f.license_num,
           f.is_wav_request, f.n_valid_wait, f.sum_wait_s,
           dayofweek(f.request_date) as day_of_week
    from {{ ref('fct_zone_hour') }} f
    join {{ ref('dim_hour') }} h using (hour_of_day)
),
k_base as (
    select
        *,
        sum(sum_wait_s) over w_k / nullif(sum(n_valid_wait) over w_k, 0) / 60.0 as base_k_mean_min
    from k_today
    window w_k as (
        partition by location_id, hour_of_day, license_num, is_wav_request, day_of_week
        order by request_date
        range between interval {{ w }} days preceding and interval 1 day preceding
    )
),
mix as (
    select
        k.request_date, k.location_id, k.daypart,
        sum(k.n_valid_wait * coalesce(k.base_k_mean_min,
                                       c.base_sum_wait_s / nullif(c.base_n_valid, 0) / 60.0))
          / nullif(sum(k.n_valid_wait), 0)                                     as expected_mix_wait_min,
        sum(k.n_valid_wait) filter (where k.base_k_mean_min is not null)
          / nullif(sum(k.n_valid_wait), 0)                                     as mix_coverage
    from k_base k
    join cell_base c using (request_date, location_id, daypart)
    where k.n_valid_wait > 0
    group by all
),

measured as (
    select
        c.*,
        c.base_sum_wait_s / nullif(c.base_n_valid, 0) / 60.0                  as base_wait_mean_min,
        c.base_n_long / nullif(c.base_n_valid, 0)                             as base_long_wait_share,
        c.base_n_requests / nullif(c.base_n_days, 0)                          as base_requests_per_day,
        c.base_sum_dispatch_s / nullif(c.base_n_on_scene, 0) / 60.0           as base_dispatch_mean_min,
        c.base_sum_boarding_s / nullif(c.base_n_on_scene, 0) / 60.0           as base_boarding_mean_min,
        c.base_n_dropoffs / nullif(c.base_n_requests, 0)                      as base_supply_ratio,
        c.base_sum_fare / nullif(c.base_sum_miles, 0)                         as base_fare_per_mile,
        m.expected_mix_wait_min,
        m.mix_coverage
    from cell_base c
    left join mix m using (request_date, location_id, daypart)
),

effects as (
    select
        *,
        wait_mean_min - base_wait_mean_min                                    as excess_wait_min,
        expected_mix_wait_min - base_wait_mean_min                            as mix_effect_min,
        wait_mean_min - expected_mix_wait_min                                 as performance_effect_min,
        -- standard error of (today's mean - baseline mean), Welch style
        sqrt(power(wait_sd_min, 2) / nullif(n_valid_wait, 0)
             + greatest(base_sum_wait_sq_min / nullif(base_n_valid, 0)
                        - power(base_sum_wait_s / nullif(base_n_valid, 0) / 60.0, 2), 0)
               / nullif(base_n_valid, 0))                                     as effect_se_min,
        n_requests / nullif(base_requests_per_day, 0) - 1                     as demand_change_pct,
        dispatch_mean_min - base_dispatch_mean_min                            as dispatch_delta_min,
        boarding_mean_min - base_boarding_mean_min                            as boarding_delta_min,
        supply_ratio / nullif(base_supply_ratio, 0) - 1                       as supply_ratio_change_pct,
        fare_per_mile / nullif(base_fare_per_mile, 0) - 1                     as fare_per_mile_change_pct,
        n_on_scene / nullif(n_valid_wait, 0)                                  as on_scene_coverage
    from measured
)

select
    e.*,
    performance_effect_min / nullif(effect_se_min, 0)                          as performance_z,
    greatest(performance_effect_min, 0) * n_valid_wait                         as excess_rider_minutes,
    z.zone_name,
    z.borough,
    z.is_airport,
    (
        not z.is_unknown
        and base_n_days >= 2
        and n_valid_wait >= {{ var('min_trips') }}
        and performance_effect_min >= {{ var('flag_min_excess_minutes') }}
        and performance_effect_min / nullif(effect_se_min, 0) >= {{ var('flag_min_z') }}
    )                                                                          as is_flagged
from effects e
join {{ ref('dim_zone') }} z using (location_id)

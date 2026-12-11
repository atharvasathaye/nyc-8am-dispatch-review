-- The 8 AM list: for each date, flagged zone-dayparts scored on four explainable components.
--   severity    : extra minutes per trip from performance (capped)
--   volume      : affected trips (log scaled, capped)
--   persistence : share of the last N days the same zone-daypart was flagged
--   confidence  : statistical strength (z) discounted by the share of excluded records
{% set pw = var('persistence_window_days') %}
with p as (
    select
        *,
        sum(case when is_flagged then 1 else 0 end) over (
            partition by location_id, daypart order by request_date
            range between interval {{ pw - 1 }} days preceding and current row
        ) as flagged_days_in_window
    from {{ ref('rpt_zone_daypart_problems') }}
),
scored as (
    select
        *,
        least(greatest(performance_effect_min, 0) / {{ var('severity_cap_minutes') }}, 1)   as severity_score,
        least(ln(1 + n_valid_wait) / ln(1 + {{ var('volume_cap_trips') }}), 1)            as volume_score,
        flagged_days_in_window / {{ pw }}.0                                                 as persistence_score,
        least(greatest(performance_z, 0) / {{ var('confidence_cap_z') }}, 1)
          * (1 - coalesce(n_excluded_wait / nullif(n_requests, 0), 0))                      as confidence_score
    from p
    where is_flagged
),
classified as (
    select
        *,
        {{ var('w_severity') }} * severity_score + {{ var('w_volume') }} * volume_score
          + {{ var('w_persistence') }} * persistence_score
          + {{ var('w_confidence') }} * confidence_score                                    as priority_score,
        case
            when coalesce(on_scene_coverage, 0) >= 0.3 and dispatch_delta_min >= 0.6 * performance_effect_min
                 and coalesce(supply_ratio_change_pct, 0) <= -0.10                          then 'driver_supply_shortfall'
            when coalesce(on_scene_coverage, 0) >= 0.3 and boarding_delta_min >= 0.5 * performance_effect_min
                                                                                             then 'pickup_friction'
            when coalesce(demand_change_pct, 0) >= 0.25                                     then 'demand_surge'
            when coalesce(n_wet_hours, 0) >= 2 or coalesce(snowfall_cm, 0) > 0               then 'weather'
            when coalesce(on_scene_coverage, 0) >= 0.3 and dispatch_delta_min >= 0.6 * performance_effect_min
                                                                                             then 'slow_dispatch'
            else 'unexplained'
        end                                                                                 as primary_driver
    from scored
)
select
    request_date                                                    as review_for_date,
    cast(request_date + interval 1 day as date)                     as briefing_date,
    row_number() over (partition by request_date order by priority_score desc, excess_rider_minutes desc) as priority_rank,
    location_id, zone_name, borough, is_airport, daypart,
    round(priority_score, 4)                                        as priority_score,
    round(severity_score, 4)                                        as severity_score,
    round(volume_score, 4)                                          as volume_score,
    round(persistence_score, 4)                                     as persistence_score,
    round(confidence_score, 4)                                      as confidence_score,
    primary_driver,
    case primary_driver
        when 'driver_supply_shortfall' then 'Check driver positioning for this zone and daypart; nearby zones with surplus dropoffs are the first place to pull supply from.'
        when 'pickup_friction'         then 'Pull a sample of trips with long arrival-to-pickup gaps and check pickup-point placement, curb access and rider notifications.'
        when 'demand_surge'            then 'Look for an event or transit disruption behind the extra requests; if it recurs, add it to the event calendar and pre-position supply.'
        when 'weather'                 then 'Review whether the wet-weather playbook started early enough for this zone and daypart.'
        when 'slow_dispatch'           then 'Drivers took longer to arrive without a clear drop in local supply; check dispatch radius and matching settings for this area.'
        else                                'No single driver explains the delay; review trip-level records before acting.'
    end                                                             as recommended_action,
    n_requests, n_valid_wait, wait_mean_min, wait_p50_min, wait_p90_min, long_wait_share,
    base_wait_mean_min, base_long_wait_share, base_requests_per_day, base_n_days,
    excess_wait_min, mix_effect_min, performance_effect_min, effect_se_min, performance_z,
    excess_rider_minutes, flagged_days_in_window,
    demand_change_pct, dispatch_delta_min, boarding_delta_min, on_scene_coverage,
    supply_ratio_change_pct, fare_per_mile_change_pct,
    precip_mm, n_wet_hours, snowfall_cm, is_holiday, day_type
from classified

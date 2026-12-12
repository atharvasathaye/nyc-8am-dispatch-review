-- Late-pickup fact (the metric contract's primary cohort): one row per pickup hour x pickup
-- zone x provider, known zones only. Additive counts; the late share is sum(n_late) / sum(n_included)
-- at whatever roll-up is reported. Rows from adjacent file months are summed into their pickup hour.
select
    {{ dbt_utils_surrogate(['pickup_hour', 'pu_location_id', 'license_num']) }} as pickup_zone_hour_key,
    pickup_hour,
    cast(pickup_hour as date)                                   as pickup_date,
    cast(date_trunc('week', pickup_hour) as date)               as week_start,
    hour(pickup_hour)                                           as hour_of_day,
    {{ time_band_sql('pickup_hour') }}                          as time_band,
    pu_location_id                                              as location_id,
    license_num,
    sum(n_included)                                             as n_included,
    sum(n_late)                                                 as n_late,
    sum(n_wait_exactly_600)                                     as n_wait_exactly_600,
    sum(sum_wait_s)                                             as sum_wait_s,
    sum(n_wait_over_60m)                                        as n_wait_over_60m,
    sum(n_wait_over_120m)                                       as n_wait_over_120m,
    sum(n_missing_on_scene)                                     as n_missing_on_scene,
    sum(n_dst_corrected)                                        as n_dst_corrected,
    sum(n_negative_wait)                                        as n_negative_wait,
    sum(n_dst_ambiguous)                                        as n_dst_ambiguous,
    sum(n_duplicate)                                            as n_duplicate,
    sum(n_dup_includable)                                       as n_dup_includable,
    sum(n_dup_late)                                             as n_dup_late
from {{ ref('int_trips__pickup_cohort') }}
where pickup_hour is not null and pu_location_id between 1 and 263
group by all

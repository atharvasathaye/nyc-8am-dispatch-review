-- Trip-level validation: de-duplication, DST-corrected waits and data-quality flags.
-- A view: it is only ever read by the incremental aggregations for the months being processed.
with trips as (
    select
        *,
        hash(license_num, dispatching_base_num, request_at, pickup_at, dropoff_at,
             pu_location_id, do_location_id, trip_miles, base_passenger_fare) as trip_hash
    from {{ ref('stg_tlc__hvfhv_trips') }}
),

ranked as (
    select *, row_number() over (partition by source_month, trip_hash order by request_at) as dup_rank
    from trips
),

dst as (
    select
        r.*,
        d.kind as dst_kind,
        cast(d.transition_date as timestamp) + interval 2 hour as dst_02,
        cast(d.transition_date as timestamp) + interval 3 hour as dst_03,
        cast(d.transition_date as timestamp) + interval 1 hour as dst_01
    from ranked r
    left join {{ ref('dst_transitions') }} d
      on cast(r.request_at as date) = cast(d.transition_date as date)
),

timed as (
    select
        *,
        date_diff('second', request_at, pickup_at) as wait_s_raw,
        case
            when dst_kind = 'spring_forward' and request_at < dst_02 and pickup_at >= dst_03 then -3600
            when dst_kind = 'fall_back' and request_at >= dst_01 and request_at < dst_02
                 and pickup_at < request_at and pickup_at >= dst_01 then 3600
            else 0
        end as dst_correction_s,
        coalesce(dst_kind = 'fall_back' and request_at >= dst_01 and request_at < dst_02
                 and pickup_at >= dst_02, false) as is_dst_ambiguous
    from dst
)

select
    source_month,
    license_num,
    dispatching_base_num,
    request_at,
    on_scene_at,
    pickup_at,
    dropoff_at,
    pu_location_id,
    do_location_id,
    trip_miles,
    trip_time_s,
    base_passenger_fare,
    driver_pay,
    airport_fee,
    is_shared_request,
    is_access_a_ride,
    is_wav_request,
    is_wav_match,
    trip_hash,
    dup_rank > 1                                                    as is_duplicate,
    dst_correction_s <> 0                                           as is_dst_corrected,
    is_dst_ambiguous,
    wait_s_raw + dst_correction_s                                   as wait_s,
    case when on_scene_at between request_at and pickup_at
         then date_diff('second', request_at, on_scene_at) end      as dispatch_s,
    case when on_scene_at between request_at and pickup_at
         then date_diff('second', on_scene_at, pickup_at) end       as boarding_s,
    request_at is null or pickup_at is null                         as is_missing_timestamp,
    coalesce(wait_s_raw + dst_correction_s < 0, false)              as is_negative_wait,
    coalesce(wait_s_raw + dst_correction_s
             > {{ var('max_valid_wait_minutes') }} * 60, false)     as is_over_max_wait,
    coalesce(pu_location_id not between 1 and 263, true)            as is_unknown_zone,
    strftime(pickup_at, '%Y-%m') <> source_month                    as is_out_of_month,
    coalesce(dropoff_at <= pickup_at, false)                        as is_dropoff_not_after_pickup,
    (dup_rank = 1
     and request_at is not null and pickup_at is not null
     and not is_dst_ambiguous
     and wait_s_raw + dst_correction_s between 0 and {{ var('max_valid_wait_minutes') }} * 60
    )                                                               as is_valid_wait
from timed

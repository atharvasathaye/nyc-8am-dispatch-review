{{ config(
    materialized = 'table' if var('use_snapshot') else 'incremental',
    incremental_strategy = 'delete+insert',
    unique_key = 'source_month',
    on_schema_change = 'fail'
) }}
-- The pickup cohort: every raw record, grouped by PICKUP hour x pickup zone x company.
-- This is the primary cohort of the metric contract (docs/metric_contract.md): a completed
-- ride belongs to the hour it was picked up in, so "yesterday" means rides picked up yesterday.
--
-- Every record lands in exactly one primary status, checked in this order, so the counts are
-- disjoint and add up to n_rows (the reconciliation waterfall):
--   duplicate -> missing_pickup -> missing_request -> unknown_zone -> dst_ambiguous
--   -> negative_wait -> included
-- Included rides carry secondary flags (not exclusions): waits over 60 and 120 minutes,
-- missing on_scene, DST-corrected, pickup outside the file's month.
-- Long waits are NOT capped here (unlike the request-hour model, which caps at 45 minutes).
--
-- Late pickup = wait_s > 600 (600 s exactly is on time; 601 s is late).
{% if var('use_snapshot') %}
select * from {{ source('snapshot', 'pickup_cohort') }}
{% else %}
with t as (
    select
        *,
        case
            when is_duplicate                then 'duplicate'
            when pickup_at is null           then 'missing_pickup'
            when request_at is null          then 'missing_request'
            when is_unknown_zone             then 'unknown_zone'
            when is_dst_ambiguous            then 'dst_ambiguous'
            when wait_s < 0                  then 'negative_wait'
            else 'included'
        end as primary_status,
        -- what a duplicate would have been had it been kept (duplicate sensitivity)
        (pickup_at is not null and request_at is not null and not is_unknown_zone
         and not is_dst_ambiguous and wait_s >= 0) as would_be_included
    from {{ ref('int_trips__validated') }}
)
select
    source_month,
    date_trunc('hour', pickup_at)                                            as pickup_hour,
    pu_location_id,
    license_num,
    count(*)                                                                 as n_rows,
    count(*) filter (where primary_status = 'duplicate')                     as n_duplicate,
    count(*) filter (where primary_status = 'missing_pickup')                as n_missing_pickup,
    count(*) filter (where primary_status = 'missing_request')               as n_missing_request,
    count(*) filter (where primary_status = 'unknown_zone')                  as n_unknown_zone,
    count(*) filter (where primary_status = 'dst_ambiguous')                 as n_dst_ambiguous,
    count(*) filter (where primary_status = 'negative_wait')                 as n_negative_wait,
    count(*) filter (where primary_status = 'included')                      as n_included,
    count(*) filter (where primary_status = 'included' and wait_s > 600)     as n_late,
    count(*) filter (where primary_status = 'included' and wait_s = 600)     as n_wait_exactly_600,
    sum(wait_s) filter (where primary_status = 'included')                   as sum_wait_s,
    -- secondary flags on included rides
    count(*) filter (where primary_status = 'included' and wait_s > 3600)    as n_wait_over_60m,
    count(*) filter (where primary_status = 'included' and wait_s > 7200)    as n_wait_over_120m,
    sum(wait_s) filter (where primary_status = 'included' and wait_s > 3600) as sum_wait_s_over_60m,
    sum(wait_s) filter (where primary_status = 'included' and wait_s > 7200) as sum_wait_s_over_120m,
    count(*) filter (where primary_status = 'included' and on_scene_at is null) as n_missing_on_scene,
    count(*) filter (where primary_status = 'included' and is_dst_corrected) as n_dst_corrected,
    count(*) filter (where primary_status = 'included' and is_out_of_month)  as n_out_of_month,
    -- duplicate sensitivity: duplicates that would otherwise count, and how many of those are late
    count(*) filter (where primary_status = 'duplicate' and would_be_included) as n_dup_includable,
    count(*) filter (where primary_status = 'duplicate' and would_be_included and wait_s > 600) as n_dup_late,
    {{ pickup_histogram_columns("primary_status = 'included'") }}
from t
group by all
{% endif %}

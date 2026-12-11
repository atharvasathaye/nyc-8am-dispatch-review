-- Every non-duplicate trip with a request time lands in exactly one zone-hour row.
with agg as (
    select source_month, license_num, sum(n_requests) as n from {{ ref('int_trips__zone_hour') }} group by all
), dq as (
    select source_month, license_num, n_rows - n_duplicate - n_missing_request as n from {{ ref('int_dq__monthly') }}
)
select * from agg full outer join dq using (source_month, license_num)
where coalesce(agg.n, -1) <> coalesce(dq.n, -1)

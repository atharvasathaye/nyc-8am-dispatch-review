-- fct_zone_hour keeps only request dates inside the loaded months. The rows it drops should be
-- the few trips requested late on the day before the first month (they sit in its file because
-- TLC splits files by pickup time). Fail if more than 0.01% of requests are dropped.
with t as (
    select sum(n_requests) as n from {{ ref('int_trips__zone_hour') }}
), f as (
    select sum(n_requests) as n from {{ ref('fct_zone_hour') }}
)
select t.n as source_requests, f.n as fact_requests
from t, f
where t.n - f.n > 0.0001 * t.n or f.n > t.n

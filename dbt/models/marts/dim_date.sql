with bounds as (
    select min(cast(request_hour as date)) as d0, max(cast(request_hour as date)) as d1
    from {{ ref('int_trips__zone_hour') }}
),
spine as (
    select cast(unnest(generate_series(d0, d1, interval 1 day)) as date) as date_day from bounds
)
select
    s.date_day,
    dayofweek(s.date_day)                               as day_of_week,      -- 0 = Sunday
    dayname(s.date_day)                                 as day_name,
    dayofweek(s.date_day) in (0, 6)                     as is_weekend,
    h.holiday_date is not null                          as is_holiday,
    h.holiday_name,
    date_trunc('week', s.date_day)::date                as week_start,
    strftime(s.date_day, '%Y-%m')                       as year_month,
    case when dayofweek(s.date_day) in (0, 6) or h.holiday_date is not null
         then 'weekend_or_holiday' else 'weekday' end   as day_type
from spine s
left join {{ ref('stg_reference__holidays') }} h on h.holiday_date = s.date_day

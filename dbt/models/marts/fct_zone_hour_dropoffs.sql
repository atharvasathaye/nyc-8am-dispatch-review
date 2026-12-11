-- Dropoffs per zone x hour x company (supply proxy). Kept separate from fct_zone_hour so
-- neither fact double counts when a BI tool slices by the WAV flag.
select
    {{ dbt_utils_surrogate(['dropoff_hour', 'do_location_id', 'license_num']) }} as zone_dropoff_hour_key,
    dropoff_hour,
    cast(dropoff_hour as date) as dropoff_date,
    hour(dropoff_hour)         as hour_of_day,
    do_location_id             as location_id,
    license_num,
    sum(n_dropoffs)            as n_dropoffs
from {{ ref('int_trips__zone_hour_dropoffs') }}
group by all

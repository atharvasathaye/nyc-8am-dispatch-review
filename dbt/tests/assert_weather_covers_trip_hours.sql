{{ config(severity = 'warn') }}
-- Every hour with trips should have a weather observation.
select distinct f.request_hour
from {{ ref('fct_zone_hour') }} f
left join {{ ref('fct_weather_hourly') }} w on w.weather_hour_local = f.request_hour
where w.weather_hour_local is null

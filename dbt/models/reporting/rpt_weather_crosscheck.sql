-- Source verification: modelled hourly precipitation (Open-Meteo) vs the Central Park station (NOAA).
with modelled as (
    select cast(weather_hour_local as date) as obs_date, sum(precipitation_mm) as modelled_precip_mm,
           avg(temperature_c) as modelled_mean_temp_c
    from {{ ref('stg_reference__weather_hourly') }}
    group by 1
)
select s.obs_date, s.precipitation_mm as station_precip_mm, m.modelled_precip_mm,
       (s.tmax_c + s.tmin_c) / 2 as station_mid_temp_c, m.modelled_mean_temp_c,
       (s.precipitation_mm >= 1) = (m.modelled_precip_mm >= 1) as wet_day_agrees
from {{ ref('stg_reference__weather_station_daily') }} s
join modelled m using (obs_date)

select
    cast(weather_hour_local as timestamp)      as weather_hour_local,
    cast(weather_hour_utc as timestamp)        as weather_hour_utc,
    cast(temperature_2m as double)             as temperature_c,
    cast(precipitation as double)              as precipitation_mm,
    cast(rain as double)                       as rain_mm,
    cast(snowfall as double)                   as snowfall_cm,
    cast(snow_depth as double)                 as snow_depth_m,
    cast(wind_speed_10m as double)             as wind_speed_kmh,
    cast(weather_code as integer)              as weather_code,
    cast(cloud_cover as double)                as cloud_cover_pct
from {{ source('reference', 'weather_hourly') }}
-- the fall-back DST hour appears twice in local time; keep the first occurrence
qualify row_number() over (partition by cast(weather_hour_local as timestamp) order by weather_hour_utc) = 1

select
    weather_hour_local,
    temperature_c,
    precipitation_mm,
    snowfall_cm,
    wind_speed_kmh,
    weather_code,
    precipitation_mm >= 0.5                       as is_wet_hour,
    precipitation_mm >= 4.0                       as is_heavy_precip_hour,
    snowfall_cm > 0                               as is_snow_hour
from {{ ref('stg_reference__weather_hourly') }}

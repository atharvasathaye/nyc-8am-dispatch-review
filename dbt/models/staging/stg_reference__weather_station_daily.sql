-- NOAA GHCN-Daily, Central Park. Values arrive as text; empty strings become NULL.
select
    cast("DATE" as date)                          as obs_date,
    try_cast(nullif(trim("PRCP"), '') as double)  as precipitation_mm,
    try_cast(nullif(trim("SNOW"), '') as double)  as snowfall_mm,
    try_cast(nullif(trim("TMAX"), '') as double)  as tmax_c,
    try_cast(nullif(trim("TMIN"), '') as double)  as tmin_c
from {{ source('reference', 'weather_station_daily') }}

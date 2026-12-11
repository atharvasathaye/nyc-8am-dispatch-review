select
    location_id,
    borough,
    zone_name,
    service_zone,
    lon,
    lat,
    area_sq_mi,
    location_id in (1, 132, 138)                  as is_airport,     -- EWR, JFK, LaGuardia
    location_id in (264, 265) or borough in ('Unknown', 'N/A') as is_unknown
from {{ ref('stg_reference__zones') }}

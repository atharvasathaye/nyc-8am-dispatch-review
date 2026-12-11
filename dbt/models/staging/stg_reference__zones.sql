select
    cast(l.LocationID as integer)                         as location_id,
    trim(l.Borough)                                       as borough,
    trim(l.Zone)                                          as zone_name,
    trim(l.service_zone)                                  as service_zone,
    c.lon, c.lat, c.area_sq_mi
from {{ source('reference', 'taxi_zone_lookup') }} l
left join {{ source('reference', 'taxi_zone_centroids') }} c
  on cast(c.LocationID as integer) = cast(l.LocationID as integer)

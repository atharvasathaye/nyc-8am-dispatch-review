select hour_of_day, daypart, daypart_order, hour_label from {{ ref('hour_dayparts') }}

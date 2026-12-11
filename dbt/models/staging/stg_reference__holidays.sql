select cast(holiday_date as date) as holiday_date, holiday_name, cast(is_federal as boolean) as is_federal
from {{ source('reference', 'holidays') }}
qualify row_number() over (partition by cast(holiday_date as date) order by holiday_name) = 1

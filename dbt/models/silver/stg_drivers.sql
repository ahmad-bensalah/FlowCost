select
    cast(day as date)          as day,
    site,
    kind,
    customer,
    holiday,
    event,
    flights,
    sensors,
    scheduled_people,
    people_tracked
from {{ bronze('business/drivers.parquet') }}

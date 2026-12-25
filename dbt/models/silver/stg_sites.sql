select site, kind, customer, sensors, yearly_people, cast(go_live as date) as go_live, lifecycle, planned
from {{ bronze('business/sites.parquet') }}

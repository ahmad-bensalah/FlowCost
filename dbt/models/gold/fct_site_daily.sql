-- Daily cost per live site next to its business drivers: the training table of the forecasts.
with cost as (
    select day, site, sum(cost) as cost
    from {{ ref('fct_cost_allocated') }}
    group by 1, 2
),
d as (
    select d.*, s.yearly_people, s.go_live,
           sum(d.people_tracked) over (partition by d.site order by d.day) as cum_people,
           sum(d.sensors) over (partition by d.site order by d.day) as cum_sensor_days
    from {{ ref('stg_drivers') }} d
    join {{ ref('stg_sites') }} s using (site)
    where d.sensors > 0
)
select d.day, d.site, d.kind, d.customer, coalesce(c.cost, 0) as cost,
       d.people_tracked, d.scheduled_people, d.flights, d.sensors, d.holiday, d.event,
       d.cum_people, d.cum_sensor_days, d.yearly_people, d.go_live
from d
left join cost c using (day, site)

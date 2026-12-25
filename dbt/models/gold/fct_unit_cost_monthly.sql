-- Unit economics: cost per 1,000 people tracked and per sensor, per site and month.
select
    date_trunc('month', day)::date                         as month,
    site,
    any_value(kind)                                        as kind,
    count(*)                                               as days_live,
    sum(cost)                                              as cost,
    sum(people_tracked)                                    as people_tracked,
    avg(sensors)                                           as sensors,
    1000 * sum(cost) / nullif(sum(people_tracked), 0)      as cost_per_1k_people,
    sum(cost) / nullif(avg(sensors), 0)                    as cost_per_sensor
from {{ ref('fct_site_daily') }}
group by 1, 2

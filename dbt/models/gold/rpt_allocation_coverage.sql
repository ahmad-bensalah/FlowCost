-- How each month's cost reached a site: tag, resource name, EKS split or shared split.
with m as (
    select date_trunc('month', day)::date as month, method, sum(cost) as cost
    from {{ ref('fct_cost_allocated') }}
    group by 1, 2
)
select month, method, cost, cost / sum(cost) over (partition by month) as share
from m

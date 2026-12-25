-- Daily cost per site, service and tag values: what the anomaly explanations decompose.
select day, site, product_code, usage_type, environment, team, method, sum(cost) as cost
from {{ ref('fct_cost_allocated') }}
group by all

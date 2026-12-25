select day, site, environment, team, sum(cost) as cost
from {{ ref('fct_cost_allocated') }}
group by all

-- Kubernetes cost allocation from CUR 2.0 split cost allocation data: one row per cluster namespace and day.
select day, eks_namespace as namespace, sum(split_cost) as allocated_cost, count(distinct split_parent) as nodes
from {{ ref('stg_usage') }}
where split_parent is not null
group by 1, 2

-- EKS split rows of a node and day must add up to that node's own cost.
with s as (select day, split_parent r, sum(split_cost) c from {{ ref('stg_usage') }} where split_parent is not null group by 1, 2),
p as (select day, resource_id r, sum(cost) c from {{ ref('stg_usage') }} where split_parent is null group by 1, 2)
select s.* from s join p using (day, r) where abs(s.c - p.c) > 0.0001

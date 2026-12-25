-- Billable cost rows with each EKS node replaced by its split cost allocation rows,
-- so that every dollar appears once and pod cost carries its namespace (= site).
with u as (select * from {{ ref('stg_usage') }}),
split_parents as (select distinct day, split_parent as resource_id from u where split_parent is not null)
select u.day, u.account_name, u.product_code, u.usage_type, u.resource_id,
       case when u.split_parent is not null then u.split_cost else u.cost end as cost,
       u.split_parent is not null as is_split,
       u.tag_site, u.tag_customer, u.tag_environment, u.tag_team, u.eks_namespace
from u
left join split_parents p on u.day = p.day and u.resource_id = p.resource_id and u.split_parent is null
where p.resource_id is null

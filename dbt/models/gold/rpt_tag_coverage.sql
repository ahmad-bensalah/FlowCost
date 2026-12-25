-- Share of billable cost carrying each required tag, per month. For EKS pods the namespace label
-- (aws:eks:namespace, from split cost allocation data) stands for the site and customer tags.
with u as (
    select date_trunc('month', day)::date as month, cost,
           tag_site is not null or eks_namespace is not null as has_site,
           tag_customer is not null or eks_namespace is not null as has_customer,
           tag_environment is not null as has_environment,
           tag_team is not null as has_team
    from {{ ref('stg_cost_rows') }}
)
select month, tag_key, sum(cost) as total_cost,
       sum(case when tagged then cost else 0 end) as tagged_cost,
       sum(case when tagged then cost else 0 end) / nullif(sum(cost), 0) as coverage
from (
    select month, cost, 'site' as tag_key, has_site as tagged from u
    union all select month, cost, 'customer', has_customer from u
    union all select month, cost, 'environment', has_environment from u
    union all select month, cost, 'team', has_team from u
)
group by 1, 2

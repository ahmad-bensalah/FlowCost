-- Every dollar of billable usage, assigned to one site, environment and team.
--   tag               : the resource carries a site tag
--   resource_name     : no tag, but the resource name follows the flowcost-<site>-* convention
--   eks_split         : EKS node cost split per namespace by CUR 2.0 split cost allocation data
--   shared_by_sensors : shared cost (clusters, non-prod fleets, idle IPs) split by the sensors live that day
with labelled as (
    select
        r.*,
        coalesce(r.tag_environment,
                 case when r.account_name like '%prod' then 'prod' else r.account_name end) as environment,
        coalesce(r.tag_team, 'untagged') as team,
        nullif({{ site_from_name('r.resource_id') }}, '') as name_site
    from {{ ref('stg_cost_rows') }} r
),
base as (
    select day, product_code, usage_type, resource_id, account_name, environment, team, cost,
           case when is_split then eks_namespace else coalesce(tag_site, name_site) end as site,
           case when is_split then 'eks_split'
                when tag_site is not null then 'tag'
                when name_site is not null then 'resource_name' end as method
    from labelled
),
weights as (
    select day, site, sensors / sum(sensors) over (partition by day) as w
    from {{ ref('stg_drivers') }}
    where sensors > 0
)
select day, site, environment, team, product_code, usage_type, resource_id, account_name, cost, method
from base
where site is not null
union all
select b.day, w.site, b.environment, b.team, b.product_code, b.usage_type, b.resource_id, b.account_name,
       b.cost * w.w as cost, 'shared_by_sensors' as method
from base b
join weights w on b.day = w.day
where b.site is null

-- Resources missing at least one required tag, with their cost over the last 30 days of data.
with last as (select max(day) as d from {{ ref('stg_cost_rows') }}),
u as (
    select r.* from {{ ref('stg_cost_rows') }} r, last
    where not r.is_split and r.day > last.d - interval 30 day
)
select resource_id, any_value(account_name) as account_name, any_value(product_code) as product_code,
       list_sort(list_distinct(flatten(list(
           list_filter(['site', 'customer', 'environment', 'team'],
               lambda k: (k = 'site' and tag_site is null) or (k = 'customer' and tag_customer is null)
                 or (k = 'environment' and tag_environment is null) or (k = 'team' and tag_team is null)))))) as missing,
       sum(cost) as cost_30d
from u
where tag_site is null or tag_customer is null or tag_environment is null or tag_team is null
group by 1
order by cost_30d desc

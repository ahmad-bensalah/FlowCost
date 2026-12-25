-- Allocation must neither create nor lose cost: per month, allocated = billable usage (split rows excluded).
with a as (select date_trunc('month', day) m, sum(cost) c from {{ ref('fct_cost_allocated') }} group by 1),
u as (select date_trunc('month', day) m, sum(cost) c from {{ ref('stg_usage') }} where split_parent is null group by 1)
select u.m, u.c, a.c from u left join a using (m) where abs(u.c - coalesce(a.c, 0)) > 0.01

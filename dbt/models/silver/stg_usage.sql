-- Billable usage only: no tax, credit or refund lines (the forecasts are pre-tax, like Cost Explorer's default).
select *
from {{ ref('stg_line_items') }}
where line_item_type in ('Usage', 'SavingsPlanCoveredUsage', 'DiscountedUsage')

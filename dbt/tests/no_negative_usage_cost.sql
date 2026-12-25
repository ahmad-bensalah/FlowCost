select * from {{ ref('stg_usage') }} where cost < 0

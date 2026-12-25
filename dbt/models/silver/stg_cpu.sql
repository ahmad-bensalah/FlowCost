select cast(day as date) as day, resource_id, role, cpu_p95
from {{ bronze('business/cloudwatch_cpu.parquet') }}

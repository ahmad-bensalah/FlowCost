output "export_s3_uri" {
  value = "s3://${aws_s3_bucket.exports.bucket}/${local.prefix}/${local.export_name}/data/"
}

output "query_columns" {
  value = local.columns
}

output "table_configurations" {
  value = aws_bcmdataexports_export.cur2.export[0].data_query[0].table_configurations["COST_AND_USAGE_REPORT"]
}

output "lifecycle_transitions" {
  value = [for t in aws_s3_bucket_lifecycle_configuration.exports.rule[0].transition : t.storage_class]
}

output "budget_notifications" {
  value = length(aws_budgets_budget.monthly.notification)
}

output "export_s3_uri" {
  value = module.billing.export_s3_uri
}

output "site_buckets" {
  value = { for k, m in module.site : k => m.bucket }
}

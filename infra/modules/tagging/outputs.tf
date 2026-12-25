output "policy_json" {
  value = jsonencode(local.policy)
}

output "required_keys" {
  value = keys(local.policy.tags)
}

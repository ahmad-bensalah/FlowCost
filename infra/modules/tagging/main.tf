# AWS Organizations tag policy: the four allocation keys, their case, and the allowed values
# where the list is closed. Enforced on the resource types FlowCost allocates.
locals {
  enforced = ["ec2:instance", "ec2:volume", "s3:bucket", "kinesis:stream", "logs:log-group", "eks:nodegroup"]
  policy = {
    tags = {
      site = {
        tag_key      = { "@@assign" = "site" }
        enforced_for = { "@@assign" = local.enforced }
      }
      customer = {
        tag_key      = { "@@assign" = "customer" }
        enforced_for = { "@@assign" = local.enforced }
      }
      environment = {
        tag_key      = { "@@assign" = "environment" }
        tag_value    = { "@@assign" = ["prod", "staging", "dev"] }
        enforced_for = { "@@assign" = local.enforced }
      }
      team = {
        tag_key      = { "@@assign" = "team" }
        tag_value    = { "@@assign" = ["perception", "data", "platform"] }
        enforced_for = { "@@assign" = local.enforced }
      }
    }
  }
}

resource "aws_organizations_policy" "tags" {
  count       = var.target_id == "" ? 0 : 1
  name        = "flowcost-allocation-tags"
  description = "site, customer, environment and team on every allocatable resource"
  type        = "TAG_POLICY"
  content     = jsonencode(local.policy)
}

resource "aws_organizations_policy_attachment" "tags" {
  count     = var.target_id == "" ? 0 : 1
  policy_id = aws_organizations_policy.tags[0].id
  target_id = var.target_id
}

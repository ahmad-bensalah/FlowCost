# Placeholder ids for an offline plan (no AWS account). 123456789012 is the AWS documentation example id.
offline              = true
account_id           = "123456789012"
export_bucket        = "flowcost-cur-exports-example"
budget_monthly_usd   = 40000
eks_cluster_name     = "prod-euw3"
eks_node_role_arn    = "arn:aws:iam::123456789012:role/flowcost-eks-node"
eks_subnet_ids       = ["subnet-0aaaaaaaaaaaaaaa1", "subnet-0aaaaaaaaaaaaaaa2"]
tag_policy_target_id = "ou-abcd-11111111"

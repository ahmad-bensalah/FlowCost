# Offline tests: mock AWS providers, nothing is created. Run with `tofu test`.
mock_provider "aws" {}

mock_provider "aws" {
  alias = "us_east_1"
}

variables {
  offline              = true
  account_id           = "123456789012"
  export_bucket        = "flowcost-cur-exports-test"
  budget_monthly_usd   = 40000
  budget_emails        = ["finops@example.com"]
  tag_policy_target_id = "ou-abcd-11111111"
  eks_cluster_name     = "prod-euw3"
  eks_node_role_arn    = "arn:aws:iam::123456789012:role/flowcost-eks-node"
  eks_subnet_ids       = ["subnet-0aaaaaaaaaaaaaaa1"]
  eks_nodes            = 4
  sites = {
    "apt-01" = { kind = "airport", customer = "cust-a", sensors = 420 }
    "stn-03" = { kind = "station", customer = "cust-e", sensors = 70, lifecycle = false }
  }
}

run "cur2_export_is_daily_resource_level_with_split_cost" {
  command = plan
  assert {
    condition     = length(module.billing.query_columns) == length(distinct(module.billing.query_columns))
    error_message = "duplicate column in the export query"
  }
  assert {
    condition     = contains(module.billing.query_columns, "resource_tags") && contains(module.billing.query_columns, "split_line_item_split_cost")
    error_message = "the export must carry resource_tags and split cost allocation columns"
  }
  assert {
    condition = (module.billing.table_configurations["TIME_GRANULARITY"] == "DAILY"
      && module.billing.table_configurations["INCLUDE_RESOURCES"] == "TRUE"
    && module.billing.table_configurations["INCLUDE_SPLIT_COST_ALLOCATION_DATA"] == "TRUE")
    error_message = "CUR 2.0 must be daily, resource level, with split cost allocation data"
  }
  assert {
    condition     = module.billing.lifecycle_transitions == ["STANDARD_IA", "GLACIER_IR"]
    error_message = "exports move to Standard-IA then Glacier IR"
  }
  assert {
    condition     = module.billing.budget_notifications == 2
    error_message = "budget alerts at 80% actual and 100% forecasted"
  }
}

run "export_bucket_ages_data_out" {
  command = plan
  assert {
    condition     = length(module.billing.export_s3_uri) > 0 && startswith(module.billing.export_s3_uri, "s3://flowcost-cur-exports-test/cur/")
    error_message = "unexpected export location"
  }
}

run "shards_follow_sensors" {
  command = plan
  assert {
    condition     = module.site["apt-01"].shards == 35 && module.site["stn-03"].shards == 6
    error_message = "one Kinesis shard per 12 sensors"
  }
}

run "tag_policy_covers_the_allocation_keys" {
  command = plan
  assert {
    condition     = toset(module.tagging.required_keys) == toset(["site", "customer", "environment", "team"])
    error_message = "the tag policy must hold exactly the four allocation keys"
  }
}

run "shared_nodes_scale_with_sensors" {
  command = plan
  assert {
    condition     = aws_eks_node_group.perception.tags["cost_scaling"] == "per_sensor" && aws_eks_node_group.perception.scaling_config[0].max_size == 8
    error_message = "node group must be tagged per_sensor with max = 2 x desired"
  }
}

run "budget_rejects_zero" {
  command = plan
  variables {
    budget_monthly_usd = 0
  }
  expect_failures = [var.budget_monthly_usd]
}

run "site_id_is_validated" {
  command = plan
  variables {
    sites = { "Airport One" = { kind = "airport", customer = "cust-a", sensors = 10 } }
  }
  expect_failures = [var.sites]
}

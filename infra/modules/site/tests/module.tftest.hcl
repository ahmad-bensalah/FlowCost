mock_provider "aws" {}

variables {
  site     = "apt-09"
  kind     = "airport"
  customer = "cust-z"
  sensors  = 25
}

run "tags_and_names" {
  command = plan
  assert {
    condition     = aws_s3_bucket.tracks.bucket == "flowcost-apt-09-tracks"
    error_message = "bucket name must follow flowcost-<site>-*"
  }
  assert {
    condition = alltrue([for t in [aws_s3_bucket.tracks.tags, aws_kinesis_stream.points.tags, aws_cloudwatch_log_group.tracking.tags] :
    alltrue([for k in ["site", "customer", "environment", "team", "cost_scaling"] : contains(keys(t), k)])])
    error_message = "every site resource carries site, customer, environment, team and cost_scaling"
  }
  assert {
    condition     = aws_kinesis_stream.points.shard_count == 3
    error_message = "25 sensors need 3 shards"
  }
  assert {
    condition     = length(aws_s3_bucket_lifecycle_configuration.tracks) == 1
    error_message = "lifecycle rule is on by default"
  }
  assert {
    condition     = aws_cloudwatch_log_group.tracking.retention_in_days == 30
    error_message = "logs are kept 30 days"
  }
}

run "no_lifecycle_when_disabled" {
  command = plan
  variables {
    s3_lifecycle = false
  }
  assert {
    condition     = length(aws_s3_bucket_lifecycle_configuration.tracks) == 0
    error_message = "lifecycle rule must follow the flag"
  }
}

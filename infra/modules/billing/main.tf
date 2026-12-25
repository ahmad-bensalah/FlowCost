terraform {
  required_providers {
    aws = {
      source                = "hashicorp/aws"
      configuration_aliases = [aws.us_east_1]
    }
  }
}

locals {
  prefix      = "cur"
  export_name = "flowcost-cur2"
  tags        = { site = "shared", customer = "shared", team = "platform", cost_scaling = "fixed" }
  # Columns the FlowCost pipeline reads (dbt/models/silver/stg_line_items.sql).
  columns = [
    "bill_billing_period_start_date", "bill_billing_period_end_date", "bill_payer_account_id",
    "identity_line_item_id", "line_item_usage_start_date", "line_item_usage_end_date",
    "line_item_usage_account_id", "line_item_usage_account_name", "line_item_line_item_type",
    "line_item_product_code", "line_item_usage_type", "line_item_operation", "line_item_resource_id",
    "line_item_usage_amount", "line_item_unblended_cost", "line_item_unblended_rate",
    "pricing_public_on_demand_cost", "pricing_unit", "product_region_code", "product_instance_type",
    "resource_tags", "split_line_item_parent_resource_id", "split_line_item_split_cost",
    "split_line_item_unused_cost", "split_line_item_split_usage_ratio",
    "savings_plan_savings_plan_effective_cost",
  ]
}

resource "aws_s3_bucket" "exports" {
  bucket = var.bucket
  tags   = local.tags
}

resource "aws_s3_bucket_public_access_block" "exports" {
  bucket                  = aws_s3_bucket.exports.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "exports" {
  bucket = aws_s3_bucket.exports.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# Exports are read in the first weeks; older billing periods are kept cheaply for audits.
resource "aws_s3_bucket_lifecycle_configuration" "exports" {
  bucket = aws_s3_bucket.exports.id
  rule {
    id     = "age-out-exports"
    status = "Enabled"
    filter {
      prefix = "${local.prefix}/"
    }
    transition {
      days          = 30
      storage_class = "STANDARD_IA"
    }
    transition {
      days          = 90
      storage_class = "GLACIER_IR"
    }
    noncurrent_version_expiration {
      noncurrent_days = 30
    }
  }
}

data "aws_iam_policy_document" "exports" {
  statement {
    sid       = "DataExportsWrite"
    actions   = ["s3:PutObject", "s3:GetBucketPolicy"]
    resources = [aws_s3_bucket.exports.arn, "${aws_s3_bucket.exports.arn}/*"]
    principals {
      type        = "Service"
      identifiers = ["bcm-data-exports.amazonaws.com", "billingreports.amazonaws.com"]
    }
    condition {
      test     = "StringLike"
      variable = "aws:SourceAccount"
      values   = [var.account_id]
    }
    condition {
      test     = "StringLike"
      variable = "aws:SourceArn"
      values = [
        "arn:aws:cur:us-east-1:${var.account_id}:definition/*",
        "arn:aws:bcm-data-exports:us-east-1:${var.account_id}:export/*",
      ]
    }
  }
}

resource "aws_s3_bucket_policy" "exports" {
  bucket = aws_s3_bucket.exports.id
  policy = data.aws_iam_policy_document.exports.json
}

resource "aws_bcmdataexports_export" "cur2" {
  provider = aws.us_east_1
  export {
    name        = local.export_name
    description = "CUR 2.0, daily, resource level, with EKS split cost allocation. Read by FlowCost."
    data_query {
      query_statement = "SELECT ${join(", ", local.columns)} FROM COST_AND_USAGE_REPORT"
      table_configurations = {
        COST_AND_USAGE_REPORT = {
          TIME_GRANULARITY                      = "DAILY"
          INCLUDE_RESOURCES                     = "TRUE"
          INCLUDE_SPLIT_COST_ALLOCATION_DATA    = "TRUE"
          INCLUDE_MANUAL_DISCOUNT_COMPATIBILITY = "FALSE"
        }
      }
    }
    destination_configurations {
      s3_destination {
        s3_bucket = aws_s3_bucket.exports.bucket
        s3_prefix = local.prefix
        s3_region = aws_s3_bucket.exports.region
        s3_output_configurations {
          overwrite   = "OVERWRITE_REPORT"
          format      = "PARQUET"
          compression = "PARQUET"
          output_type = "CUSTOM"
        }
      }
    }
    refresh_cadence {
      frequency = "SYNCHRONOUS"
    }
  }
  tags = local.tags
}

resource "aws_budgets_budget" "monthly" {
  provider     = aws.us_east_1
  name         = "flowcost-monthly"
  budget_type  = "COST"
  limit_amount = format("%.2f", var.budget_monthly_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"
  cost_types {
    include_tax    = false
    include_credit = false
    include_refund = false
  }
  dynamic "notification" {
    for_each = length(var.budget_emails) > 0 ? [
      { type = "ACTUAL", threshold = 80 },
      { type = "FORECASTED", threshold = 100 },
    ] : []
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value.threshold
      threshold_type             = "PERCENTAGE"
      notification_type          = notification.value.type
      subscriber_email_addresses = var.budget_emails
    }
  }
  tags = local.tags
}

# Per-site resources. Names follow flowcost-<site>-*, which the CUR allocation also reads when a
# tag is missing. cost_scaling says which forecast driver a resource's cost follows.
locals {
  base = { site = var.site, customer = var.customer, environment = "prod" }
}

resource "aws_s3_bucket" "tracks" {
  bucket = "flowcost-${var.site}-tracks"
  tags   = merge(local.base, { team = "data", cost_scaling = "footfall" })
}

resource "aws_s3_bucket_lifecycle_configuration" "tracks" {
  count  = var.s3_lifecycle ? 1 : 0
  bucket = aws_s3_bucket.tracks.id
  rule {
    id     = "tracks-to-ia-then-glacier-ir"
    status = "Enabled"
    filter {}
    transition {
      days          = 30
      storage_class = "STANDARD_IA"
    }
    transition {
      days          = 90
      storage_class = "GLACIER_IR"
    }
  }
}

resource "aws_kinesis_stream" "points" {
  name             = "flowcost-${var.site}-points"
  shard_count      = ceil(var.sensors / 12)
  retention_period = 24
  stream_mode_details {
    stream_mode = "PROVISIONED"
  }
  tags = merge(local.base, { team = "perception", cost_scaling = "fixed" })
}

resource "aws_cloudwatch_log_group" "tracking" {
  name              = "/flowcost/${var.site}/tracking"
  retention_in_days = 30
  tags              = merge(local.base, { team = "platform", cost_scaling = "footfall" })
}

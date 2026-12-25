# `offline = true` lets `tofu plan` run with no AWS account: the PR cost check prices that plan.
# Nothing here reads from AWS (no data sources), so a plan of new resources needs no API call.
locals {
  default_tags = {
    environment = var.environment
    managed_by  = "opentofu"
  }
}

provider "aws" {
  region                      = var.region
  skip_credentials_validation = var.offline
  skip_requesting_account_id  = var.offline
  skip_metadata_api_check     = var.offline
  default_tags {
    tags = local.default_tags
  }
}

# Data Exports and Budgets are served from us-east-1.
provider "aws" {
  alias                       = "us_east_1"
  region                      = "us-east-1"
  skip_credentials_validation = var.offline
  skip_requesting_account_id  = var.offline
  skip_metadata_api_check     = var.offline
  default_tags {
    tags = local.default_tags
  }
}

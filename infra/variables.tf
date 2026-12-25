variable "region" {
  type    = string
  default = "eu-west-3"
}

variable "offline" {
  description = "Plan without AWS credentials (CI cost check). Never apply with this set."
  type        = bool
  default     = false
}

variable "account_id" {
  description = "Account that receives the CUR 2.0 export (management or a delegated billing account)."
  type        = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "account_id must be 12 digits."
  }
}

variable "environment" {
  type    = string
  default = "prod"
}

variable "export_bucket" {
  type = string
}

variable "budget_monthly_usd" {
  type = number
  validation {
    condition     = var.budget_monthly_usd > 0
    error_message = "budget_monthly_usd must be positive."
  }
}

variable "budget_emails" {
  type    = list(string)
  default = []
}

variable "tag_policy_target_id" {
  description = "Organization root or OU id the tag policy is attached to; empty = policy not managed here."
  type        = string
  default     = ""
}

variable "eks_cluster_name" {
  type = string
}

variable "eks_node_role_arn" {
  type = string
}

variable "eks_subnet_ids" {
  type = list(string)
}

variable "eks_node_type" {
  type    = string
  default = "c6i.2xlarge"
}

variable "eks_nodes" {
  description = "Desired size of the shared perception node group."
  type        = number
}

variable "sites" {
  description = "Customer sites. One flowcost-<id>-* set of resources per entry."
  type = map(object({
    kind      = string
    customer  = string
    sensors   = number
    lifecycle = optional(bool, true)
  }))
  validation {
    condition     = alltrue([for k, v in var.sites : can(regex("^(apt|stn)-[0-9]{2}$", k)) && contains(["airport", "station"], v.kind)])
    error_message = "site ids look like apt-01 or stn-01, and kind is airport or station."
  }
}

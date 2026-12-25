variable "account_id" {
  type = string
}

variable "bucket" {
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
  type = list(string)
}

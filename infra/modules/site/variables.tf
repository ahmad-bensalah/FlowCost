variable "site" {
  type = string
  validation {
    condition     = can(regex("^(apt|stn)-[0-9]{2}$", var.site))
    error_message = "site ids look like apt-01 or stn-01."
  }
}

variable "kind" {
  type = string
  validation {
    condition     = contains(["airport", "station"], var.kind)
    error_message = "kind is airport or station."
  }
}

variable "customer" {
  type = string
}

variable "sensors" {
  type = number
}

variable "s3_lifecycle" {
  type    = bool
  default = true
}

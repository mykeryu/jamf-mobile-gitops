variable "environment" {
  description = "Rollout stage this instance of the module represents (e.g. test, prod)."
  type        = string
}

variable "name_prefix" {
  description = "Prefix added to every profile name so stages can coexist on one Jamf Pro instance (e.g. \"[TEST] \")."
  type        = string
  default     = ""
}
variable "wifi_password" {
  description = "Wi-Fi password substituted for WIFI_PASSWORD_PLACEHOLDER in profile files."
  type        = string
  sensitive   = true
  default     = ""
}
variable "payload_uuid_tag" {
  description = <<-EOT
    4 hex characters stamped into every PayloadUUID/PayloadIdentifier for this
    ring (characters 25-28 of each UUID). Jamf Pro rejects two profiles with the
    same payload UUID, so every ring after the first needs its own tag. The ring
    that deploys the files verbatim (test) leaves this empty.
  EOT

  type    = string
  default = ""

  validation {
    condition     = can(regex("^([0-9A-Fa-f]{4})?$", var.payload_uuid_tag))
    error_message = "payload_uuid_tag must be empty or exactly 4 hex characters."
  }
}

variable "profiles_dir" {
  description = "Directory holding catalog.yaml and the .mobileconfig files it references."
  type        = string
}

variable "ring_group" {
  description = <<-EOT
    The device group this stage deploys to.
      type = "static" -> a hand-picked set of device IDs (good for a test ring)
      type = "smart"  -> criteria-based membership (good for a production ring)
  EOT

  type = object({
    name       = string
    type       = string
    device_ids = optional(list(number), [])
    criteria = optional(list(object({
      name        = string
      search_type = string
      value       = string
      and_or      = optional(string, "and")
    })), [])
  })

  validation {
    condition     = contains(["static", "smart"], var.ring_group.type)
    error_message = "ring_group.type must be \"static\" or \"smart\"."
  }

  validation {
    condition     = var.ring_group.type != "smart" || length(var.ring_group.criteria) > 0
    error_message = "A smart ring group needs at least one criterion, otherwise it would match every device."
  }
}

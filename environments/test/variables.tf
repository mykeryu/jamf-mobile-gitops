# --- Connection (set via TF_VAR_* env vars in CI, never committed) ---------

variable "jamfpro_instance_fqdn" {
  description = "Jamf Pro URL, e.g. https://yourlab.jamfcloud.com"
  type        = string
}

variable "jamfpro_client_id" {
  description = "Jamf Pro API client ID."
  type        = string
  sensitive   = true
}

variable "jamfpro_client_secret" {
  description = "Jamf Pro API client secret."
  type        = string
  sensitive   = true
}

variable "wifi_password" {
  description = "Wi-Fi password substituted for WIFI_PASSWORD_PLACEHOLDER in profile files. Set via TF_VAR_wifi_password in CI, never committed."
  type        = string
  sensitive   = true
  default     = ""
}

# --- Stage settings (terraform.tfvars) -------------------------------------

variable "environment" {
  type = string
}

variable "name_prefix" {
  type    = string
  default = ""
}

variable "payload_uuid_tag" {
  type    = string
  default = ""
}

variable "ring_group" {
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
}
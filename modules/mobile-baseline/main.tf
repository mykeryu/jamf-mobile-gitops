###############################################################################
# Mobile baseline: one ring (device group) + every profile in the catalog,
# scoped to that ring. Instantiated once per rollout stage.
###############################################################################

locals {
  # Single source of truth for which profiles exist. Test and prod read the
  # same catalog, so "promotion" is just the pipeline applying prod after test.
  catalog = yamldecode(file("${var.profiles_dir}/catalog.yaml"))

  profiles = {
    for key, p in local.catalog.profiles : key => {
      name        = p.name
      file        = p.file
      description = try(p.description, "")
      level       = try(p.level, "Device Level")
    }
  }
}

# --- Ring group --------------------------------------------------------------

resource "jamfpro_static_mobile_device_group" "ring" {
  count = var.ring_group.type == "static" ? 1 : 0

  name                       = var.ring_group.name
  assigned_mobile_device_ids = var.ring_group.device_ids
}

resource "jamfpro_smart_mobile_device_group_v1" "ring" {
  count = var.ring_group.type == "smart" ? 1 : 0

  name        = var.ring_group.name
  description = "Rollout ring for ${var.environment}. Managed by Terraform."

  dynamic "criteria" {
    for_each = var.ring_group.criteria
    content {
      name        = criteria.value.name
      search_type = criteria.value.search_type
      value       = criteria.value.value
      and_or      = criteria.value.and_or
      priority    = criteria.key
    }
  }
}

locals {
  ring_group_id = tonumber(one(concat(
    jamfpro_static_mobile_device_group.ring[*].id,
    jamfpro_smart_mobile_device_group_v1.ring[*].id,
  )))
}

# --- Configuration profiles ---------------------------------------------------

resource "jamfpro_mobile_device_configuration_profile_plist" "this" {
  for_each = local.profiles

  name               = "${var.name_prefix}${each.value.name}"
  description        = trimspace("${each.value.description} [Managed by Terraform (${var.environment}). Do not edit in the console.]")
  level              = each.value.level
  deployment_method  = "Install Automatically"
  redeploy_on_update = "Newly Assigned"
  payloads           = file("${var.profiles_dir}/${each.value.file}")

  scope {
    all_mobile_devices      = false
    all_jss_users           = false
    mobile_device_group_ids = [local.ring_group_id]
  }
}

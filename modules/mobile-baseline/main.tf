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
      category_id = try(p.category_id, -1)
    }
  }

  # One set of Jamf-exported files serves every ring. Rings with a tag get the
  # same payload with ring-unique UUIDs, so promoting test -> prod is the same
  # commit, not a second copy of the file.
  uuid_pattern = "/([0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-)[0-9A-Fa-f]{4}([0-9A-Fa-f]{8})/"
  uuid_full    = "[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}"

  # Wi-Fi passwords are escaped for XML, then substituted for the placeholder
  # in each profile file before the UUID rewrite runs.
  wifi_password_xml = replace(replace(replace(var.wifi_password, "&", "&amp;"), "<", "&lt;"), ">", "&gt;")

  source_payloads = {
    for k, p in local.profiles : k => replace(file("${var.profiles_dir}/${p.file}"), "WIFI_PASSWORD_PLACEHOLDER", local.wifi_password_xml)
  }

  payloads = {
    for k, raw in local.source_payloads : k => (
      var.payload_uuid_tag == "" ? raw : replace(raw, local.uuid_pattern, "$${1}${upper(var.payload_uuid_tag)}$${2}")
    )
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
  payloads           = local.payloads[each.key]
  category_id        = each.value.category_id

  scope {
    all_mobile_devices      = false
    all_jss_users           = false
    mobile_device_group_ids = [local.ring_group_id]
  }

  lifecycle {
    precondition {
      condition     = var.payload_uuid_tag == "" || local.payloads[each.key] != local.source_payloads[each.key]
      error_message = "payload_uuid_tag left ${each.value.file} unchanged (no UUIDs found, or the tag matched by chance). Pick a different tag."
    }

    # The provider hides PayloadUUID differences from plans, so check here that
    # the rewrite kept every UUID well-formed.
    precondition {
      condition = (
        length(regexall(local.uuid_full, local.payloads[each.key])) ==
        length(regexall(local.uuid_full, local.source_payloads[each.key]))
      )
      error_message = "UUID rewrite produced malformed UUIDs in ${each.value.file}."
    }
  }
}

# Stop managing the webcliptest test profile. The Jamf objects stay in place;
# Terraform just forgets them, so payload drift checks no longer apply to it.
removed {
  from = jamfpro_mobile_device_configuration_profile_plist.this["webcliptest"]
  lifecycle {
    destroy = false
  }
}
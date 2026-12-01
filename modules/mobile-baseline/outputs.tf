output "ring_group_id" {
  description = "Jamf Pro ID of this stage's ring group."
  value       = local.ring_group_id
}

output "ring_group_name" {
  description = "Name of this stage's ring group."
  value       = var.ring_group.name
}

output "profile_names" {
  description = "Names of every profile deployed to this ring, as they appear in Jamf Pro (used by the rollout gate)."
  value       = sort([for p in jamfpro_mobile_device_configuration_profile_plist.this : p.name])
}

output "profile_ids" {
  description = "Map of catalog key -> Jamf Pro profile ID."
  value       = { for k, p in jamfpro_mobile_device_configuration_profile_plist.this : k => p.id }
}

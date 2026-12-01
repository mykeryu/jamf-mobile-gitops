environment = "prod"
name_prefix = ""

# Ring 1: lab devices for the prod ring.
# If prod is a separate Jamf Pro instance, drop the second criterion.
ring_group = {
  name       = "Ring 1 - Lab Prod"
  type       = "static"
  device_ids = [17]
}

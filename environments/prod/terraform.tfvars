environment = "prod"
name_prefix = ""

# Same profile files as test, with ring-unique payload UUIDs (Jamf rejects
# duplicates). Any 4 hex characters; must differ from every other ring's tag.
payload_uuid_tag = "BA4B"

# Ring 1: every supervised device that is NOT in the test ring, so no device
# ever receives both the [TEST] and prod copies. Empty until a second
# supervised device is enrolled; the prod health report allows an empty ring.
ring_group = {
  name = "Ring 1 - Corporate Supervised"
  type = "smart"
  criteria = [
    { name = "Supervised", search_type = "is", value = "Yes" },
    { name = "Mobile Device Group", search_type = "not member of", value = "Ring 0 - Test Devices", and_or = "and" },
  ]
}

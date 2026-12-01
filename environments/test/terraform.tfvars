environment = "test"
name_prefix = "[TEST] "

# Ring 0: hand-picked lab devices. Put your test iPhone/iPad Jamf Pro IDs here
# (Jamf Pro > Devices > the device > the number at the end of the URL).
ring_group = {
  name       = "Ring 0 - Test Devices"
  type       = "static"
  device_ids = [17]
}

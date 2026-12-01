terraform {
  required_version = ">= 1.10.0"

  required_providers {
    jamfpro = {
      source  = "deploymenttheory/jamfpro"
      version = "~> 0.43.0"
    }
  }
}

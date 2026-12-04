terraform {
  required_version = ">= 1.10.0"

  required_providers {
    jamfpro = {
      source  = "deploymenttheory/jamfpro"
      version = "~> 0.43.0"
    }
  }

  # bucket and region are supplied at init time:
  #   terraform init -backend-config="bucket=<state-bucket>" -backend-config="region=us-east-1"
  backend "s3" {
    key          = "jamf-mobile/prod.tfstate"
    encrypt      = true
    use_lockfile = true
  }
}

provider "jamfpro" {
  jamfpro_instance_fqdn               = var.jamfpro_instance_fqdn
  auth_method                         = "oauth2"
  client_id                           = var.jamfpro_client_id
  client_secret                       = var.jamfpro_client_secret
  jamfpro_load_balancer_lock          = true
  token_refresh_buffer_period_seconds = 30
}

module "baseline" {
  source = "../../modules/mobile-baseline"

  environment   = var.environment
  name_prefix   = var.name_prefix
  profiles_dir  = "${path.root}/../../profiles"
  ring_group    = var.ring_group
  wifi_password = var.wifi_password

  payload_uuid_tag = var.payload_uuid_tag
}

terraform {
  required_providers {
    hcloud = {
      source  = "hetznercloud/hcloud"
      version = "~> 1.49"
    }
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 2.25"
    }
    helm = {
      source  = "hashicorp/helm"
      version = "~> 2.12"
    }
    null = {
      source  = "hashicorp/null"
      version = "~> 3.2"
    }
  }
}

# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------

provider "hcloud" {
  token = var.hcloud_token
}

provider "kubernetes" {
  config_path = var.kubeconfig_path
}

provider "helm" {
  kubernetes {
    config_path = var.kubeconfig_path
  }
}

# ---------------------------------------------------------------------------
# Import existing zysk network (managed by zysk2 terraform)
# ---------------------------------------------------------------------------

data "hcloud_network" "zysk" {
  name = "zysk-net"
}

data "hcloud_ssh_key" "zysk" {
  name = "zysk-key"
}

data "hcloud_firewall" "zysk" {
  name = "zysk-fw"
}

data "hcloud_load_balancer" "zysk" {
  name = "zysk-lb"
}

# ---------------------------------------------------------------------------
# Scrapeme workload node (joins existing zysk K3s cluster)
# ---------------------------------------------------------------------------

resource "hcloud_server" "workload" {
  name         = "scrapeme-workload"
  server_type  = var.workload_server_type
  image        = "ubuntu-24.04"
  location     = var.location
  ssh_keys     = [data.hcloud_ssh_key.zysk.id]
  firewall_ids = [data.hcloud_firewall.zysk.id]

  network {
    network_id = data.hcloud_network.zysk.id
    ip         = "10.0.1.101"
  }

  lifecycle {
    prevent_destroy = true
    ignore_changes  = [image, user_data, ssh_keys]
  }
}

# Join the existing K3s cluster as an agent node
resource "null_resource" "k3s_agent" {
  depends_on = [hcloud_server.workload]

  connection {
    type  = "ssh"
    host  = hcloud_server.workload.ipv4_address
    user  = "root"
    agent = true
  }

  provisioner "remote-exec" {
    inline = [
      "PRIV_IFACE=$(ip -4 -o addr show | awk '/10\\.0\\.1\\.101\\//{print $2}')",
      "curl -sfL https://get.k3s.io | K3S_URL=https://10.0.1.1:6443 K3S_TOKEN=${var.k3s_token} INSTALL_K3S_VERSION=${var.k3s_version} sh -s - agent --flannel-iface=$PRIV_IFACE --node-ip=10.0.1.101 --node-label=role=scrapeme-workload",
    ]
  }
}

# Add workload node as LB target
resource "hcloud_load_balancer_target" "workload" {
  load_balancer_id = data.hcloud_load_balancer.zysk.id
  type             = "server"
  server_id        = hcloud_server.workload.id
  use_private_ip   = true

  depends_on = [null_resource.k3s_agent]
}

# ---------------------------------------------------------------------------
# Hetzner Volume for prod Postgres (survives node recreation)
# ---------------------------------------------------------------------------

resource "hcloud_volume" "prod_postgres" {
  name     = "scrapeme-prod-postgres"
  size     = 20
  location = var.location

  labels = {
    role = "postgres"
  }

  lifecycle {
    prevent_destroy = true
  }
}

resource "hcloud_volume_attachment" "prod_postgres" {
  volume_id = hcloud_volume.prod_postgres.id
  server_id = hcloud_server.workload.id
  automount = true
}

# ---------------------------------------------------------------------------
# Hetzner Volume for staging Postgres (survives node recreation)
# ---------------------------------------------------------------------------

resource "hcloud_volume" "staging_postgres" {
  name     = "scrapeme-staging-postgres"
  size     = 10
  location = var.location

  labels = {
    role = "postgres"
    env  = "staging"
  }

  lifecycle {
    prevent_destroy = true
  }
}

resource "hcloud_volume_attachment" "staging_postgres" {
  volume_id = hcloud_volume.staging_postgres.id
  server_id = hcloud_server.workload.id
  automount = true
}

# ---------------------------------------------------------------------------
# Staging environment
# ---------------------------------------------------------------------------

module "staging" {
  source = "../../modules/app-stack"

  namespace          = "scrapeme-staging"
  image              = var.image
  env_name           = "staging"
  db_password        = var.staging_db_password
  rabbitmq_password  = var.staging_rabbitmq_password
  openrouter_api_key = var.openrouter_api_key
  capsolver_api_key  = var.capsolver_api_key
  proxy_url          = var.proxy_url
  proxy_username     = var.proxy_username
  proxy_pwd          = var.proxy_pwd
  cdp_url            = var.cdp_url
  sentry_dsn         = var.sentry_dsn
  logfire_token      = var.logfire_token
  ghcr_username      = var.ghcr_username
  ghcr_token         = var.ghcr_token
  install_monitoring = false
  install_keda       = false
  grafana_password   = var.grafana_password
  lb_ip              = data.hcloud_load_balancer.zysk.ipv4
  env_prefix         = "staging"

  node_selector         = { "role" = "scrapeme-workload" }
  scraper_node_selector = { "role" = "scraper" }
  postgres_host_path    = "/mnt/staging-postgres"

  depends_on = [null_resource.k3s_agent, hcloud_volume_attachment.staging_postgres]
}

# ---------------------------------------------------------------------------
# Production environment
# ---------------------------------------------------------------------------

module "production" {
  source = "../../modules/app-stack"

  namespace          = "scrapeme"
  image              = var.image
  env_name           = "production"
  db_password        = var.db_password
  rabbitmq_password  = var.rabbitmq_password
  openrouter_api_key = var.openrouter_api_key
  capsolver_api_key  = var.capsolver_api_key
  proxy_url          = var.proxy_url
  proxy_username     = var.proxy_username
  proxy_pwd          = var.proxy_pwd
  cdp_url            = var.cdp_url
  sentry_dsn         = var.sentry_dsn
  logfire_token      = var.logfire_token
  ghcr_username      = var.ghcr_username
  ghcr_token         = var.ghcr_token
  install_monitoring = false
  install_keda       = false
  grafana_password   = var.grafana_password
  lb_ip              = data.hcloud_load_balancer.zysk.ipv4
  env_prefix         = "prod"

  node_selector         = { "role" = "scrapeme-workload" }
  scraper_node_selector = { "role" = "scraper" }
  postgres_host_path    = "/mnt/prod-postgres"

  depends_on = [module.staging, hcloud_volume_attachment.prod_postgres]
}

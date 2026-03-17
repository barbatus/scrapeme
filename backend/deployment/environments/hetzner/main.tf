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

provider "hcloud" {
  token = var.hcloud_token
}

# Network
resource "hcloud_network" "vpc" {
  name     = "scrapeme-vpc"
  ip_range = "10.0.0.0/16"
}

resource "hcloud_network_subnet" "subnet" {
  network_id   = hcloud_network.vpc.id
  type         = "cloud"
  network_zone = "eu-central"
  ip_range     = "10.0.1.0/24"
}

# SSH Key
resource "hcloud_ssh_key" "default" {
  name       = "scrapeme-default"
  public_key = file(var.ssh_public_key_path)
}

# Firewall
resource "hcloud_firewall" "k3s" {
  name = "scrapeme-k3s"

  rule {
    direction  = "in"
    protocol   = "tcp"
    port       = "22"
    source_ips = var.allowed_ips
  }

  rule {
    direction  = "in"
    protocol   = "tcp"
    port       = "6443"
    source_ips = var.allowed_ips
  }

  rule {
    direction  = "in"
    protocol   = "tcp"
    port       = "80"
    source_ips = ["0.0.0.0/0", "::/0"]
  }

  rule {
    direction  = "in"
    protocol   = "tcp"
    port       = "443"
    source_ips = ["0.0.0.0/0", "::/0"]
  }

  rule {
    direction  = "in"
    protocol   = "tcp"
    port       = "30000-32767"
    source_ips = ["0.0.0.0/0", "::/0"]
  }
}

# Master Node
resource "hcloud_server" "master" {
  name         = "scrapeme-master"
  server_type  = var.master_server_type
  image        = "ubuntu-24.04"
  location     = "fsn1"
  ssh_keys     = [hcloud_ssh_key.default.id]
  firewall_ids = [hcloud_firewall.k3s.id]

  network {
    network_id = hcloud_network.vpc.id
    ip         = "10.0.1.1"
  }

  depends_on = [hcloud_network_subnet.subnet]
}

# Workload Node
resource "hcloud_server" "workload" {
  name         = "scrapeme-workload"
  server_type  = var.workload_server_type
  image        = "ubuntu-24.04"
  location     = "fsn1"
  ssh_keys     = [hcloud_ssh_key.default.id]
  firewall_ids = [hcloud_firewall.k3s.id]

  network {
    network_id = hcloud_network.vpc.id
    ip         = "10.0.1.100"
  }

  depends_on = [hcloud_network_subnet.subnet]
}

# K3s Installation (master)
resource "null_resource" "k3s_master" {
  depends_on = [hcloud_server.master]

  connection {
    type        = "ssh"
    host        = hcloud_server.master.ipv4_address
    user        = "root"
    private_key = file(var.ssh_private_key_path)
  }

  provisioner "remote-exec" {
    inline = [
      "curl -sfL https://get.k3s.io | INSTALL_K3S_VERSION=${var.k3s_version} sh -s - --node-ip 10.0.1.1 --flannel-iface ens10 --tls-san ${hcloud_server.master.ipv4_address}",
      "until kubectl get nodes; do sleep 2; done"
    ]
  }
}

# Get K3s token
data "external" "k3s_token" {
  depends_on = [null_resource.k3s_master]

  program = ["ssh", "-o", "StrictHostKeyChecking=no",
    "root@${hcloud_server.master.ipv4_address}",
    "echo '{\"token\":\"'$(cat /var/lib/rancher/k3s/server/node-token)'\"}'"]
}

# K3s Agent (workload)
resource "null_resource" "k3s_agent_workload" {
  depends_on = [data.external.k3s_token]

  connection {
    type        = "ssh"
    host        = hcloud_server.workload.ipv4_address
    user        = "root"
    private_key = file(var.ssh_private_key_path)
  }

  provisioner "remote-exec" {
    inline = [
      "curl -sfL https://get.k3s.io | INSTALL_K3S_VERSION=${var.k3s_version} K3S_URL=https://10.0.1.1:6443 K3S_TOKEN=${data.external.k3s_token.result.token} sh -s - --node-ip 10.0.1.100 --flannel-iface ens10 --node-label role=workload"
    ]
  }
}

# Fetch kubeconfig
resource "null_resource" "kubeconfig" {
  depends_on = [null_resource.k3s_master]

  provisioner "local-exec" {
    command = "scp -o StrictHostKeyChecking=no root@${hcloud_server.master.ipv4_address}:/etc/rancher/k3s/k3s.yaml ./kubeconfig.yaml && sed -i '' 's/127.0.0.1/${hcloud_server.master.ipv4_address}/g' ./kubeconfig.yaml"
  }
}

provider "kubernetes" {
  config_path = "./kubeconfig.yaml"
}

provider "helm" {
  kubernetes {
    config_path = "./kubeconfig.yaml"
  }
}

# Load Balancer
resource "hcloud_load_balancer" "lb" {
  name               = "scrapeme-lb"
  load_balancer_type = "lb11"
  location           = "fsn1"
}

resource "hcloud_load_balancer_network" "lb_network" {
  load_balancer_id = hcloud_load_balancer.lb.id
  network_id       = hcloud_network.vpc.id
  ip               = "10.0.1.200"
}

resource "hcloud_load_balancer_service" "http" {
  load_balancer_id = hcloud_load_balancer.lb.id
  protocol         = "http"
  listen_port      = 80
  destination_port = 30080

  health_check {
    protocol = "http"
    port     = 30080
    interval = 10
    timeout  = 5
    retries  = 3
    http {
      path = "/healthz"
    }
  }
}

resource "hcloud_load_balancer_target" "master" {
  load_balancer_id = hcloud_load_balancer.lb.id
  type             = "server"
  server_id        = hcloud_server.master.id
  use_private_ip   = true
}

resource "hcloud_load_balancer_target" "workload" {
  load_balancer_id = hcloud_load_balancer.lb.id
  type             = "server"
  server_id        = hcloud_server.workload.id
  use_private_ip   = true
}

# Ingress Controller
module "ingress_controller" {
  source  = "../../modules/ingress-controller"
  install = true

  depends_on = [null_resource.kubeconfig, null_resource.k3s_agent_workload]
}

# Staging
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
  install_monitoring = true
  install_keda       = true
  grafana_password   = var.grafana_password
  lb_ip              = hcloud_load_balancer.lb.ipv4
  env_prefix         = "staging"

  depends_on = [module.ingress_controller]
}

# Production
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
  install_monitoring = false  # Shared Grafana from staging namespace
  install_keda       = true
  grafana_password   = var.grafana_password
  lb_ip              = hcloud_load_balancer.lb.ipv4
  env_prefix         = "prod"

  depends_on = [module.staging]
}

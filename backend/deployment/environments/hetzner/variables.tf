# ---------------------------------------------------------------------------
# Hetzner Cloud
# ---------------------------------------------------------------------------

variable "hcloud_token" {
  type      = string
  sensitive = true
}

variable "location" {
  type    = string
  default = "nbg1"
}

# ---------------------------------------------------------------------------
# SSH
# ---------------------------------------------------------------------------

variable "ssh_private_key_path" {
  type    = string
  default = "~/.ssh/hetzner"
}

# ---------------------------------------------------------------------------
# Existing zysk cluster
# ---------------------------------------------------------------------------

variable "kubeconfig_path" {
  type        = string
  description = "Path to zysk K3s kubeconfig"
}

variable "k3s_token" {
  type        = string
  sensitive   = true
  description = "K3s node token from zysk master (cat /var/lib/rancher/k3s/server/node-token)"
}

variable "k3s_version" {
  type    = string
  default = "v1.31.4+k3s1"
}

variable "master_ip" {
  type        = string
  description = "Public IP of the zysk K3s master node (bastion for SSH to workload)"
}

# ---------------------------------------------------------------------------
# Server sizing
# ---------------------------------------------------------------------------

variable "workload_server_type" {
  type    = string
  default = "cpx42"
}

# ---------------------------------------------------------------------------
# Kubernetes / Application
# ---------------------------------------------------------------------------

variable "image" {
  type        = string
  description = "Container image (e.g. ghcr.io/barbatus/scrapeme:latest)"
}

variable "ghcr_username" {
  type = string
}

variable "ghcr_token" {
  type      = string
  sensitive = true
}

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

variable "db_password" {
  type      = string
  sensitive = true
}

variable "staging_db_password" {
  type      = string
  sensitive = true
}

# ---------------------------------------------------------------------------
# RabbitMQ
# ---------------------------------------------------------------------------

variable "rabbitmq_password" {
  type      = string
  sensitive = true
  default   = "guest"
}

variable "staging_rabbitmq_password" {
  type      = string
  sensitive = true
  default   = "guest"
}

# ---------------------------------------------------------------------------
# API keys
# ---------------------------------------------------------------------------

variable "openrouter_api_key" {
  type      = string
  sensitive = true
  default   = ""
}

variable "capsolver_api_key" {
  type      = string
  sensitive = true
  default   = ""
}

# ---------------------------------------------------------------------------
# Scraper / Proxy
# ---------------------------------------------------------------------------

variable "proxy_url" {
  type    = string
  default = ""
}

variable "proxy_username" {
  type    = string
  default = ""
}

variable "proxy_pwd" {
  type      = string
  sensitive = true
  default   = ""
}

variable "captcha_token" {
  type      = string
  sensitive = true
  default   = ""
}

variable "cdp_url" {
  type    = string
  default = ""
}

# ---------------------------------------------------------------------------
# Observability
# ---------------------------------------------------------------------------

variable "sentry_dsn" {
  type    = string
  default = ""
}

variable "logfire_token" {
  type    = string
  default = ""
}

variable "grafana_password" {
  type      = string
  sensitive = true
  default   = "admin"
}

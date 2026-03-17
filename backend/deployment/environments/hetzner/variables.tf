variable "hcloud_token" {
  type      = string
  sensitive = true
}

variable "ssh_public_key_path" {
  type    = string
  default = "~/.ssh/id_rsa.pub"
}

variable "ssh_private_key_path" {
  type    = string
  default = "~/.ssh/id_rsa"
}

variable "allowed_ips" {
  type    = list(string)
  default = ["0.0.0.0/0"]
}

variable "master_server_type" {
  type    = string
  default = "cpx32"
}

variable "workload_server_type" {
  type    = string
  default = "cpx42"
}

variable "k3s_version" {
  type    = string
  default = "v1.31.4+k3s1"
}

variable "image" {
  type = string
}

variable "ghcr_username" {
  type = string
}

variable "ghcr_token" {
  type      = string
  sensitive = true
}

variable "db_password" {
  type      = string
  sensitive = true
}

variable "staging_db_password" {
  type      = string
  sensitive = true
}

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

variable "cdp_url" {
  type    = string
  default = ""
}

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

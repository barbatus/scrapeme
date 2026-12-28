variable "namespace" {
  type = string
}

variable "image" {
  type = string
}

variable "env_name" {
  type = string
}

variable "db_password" {
  type      = string
  sensitive = true
}

variable "rabbitmq_password" {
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

variable "captcha_token" {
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

variable "ghcr_username" {
  type = string
}

variable "ghcr_token" {
  type      = string
  sensitive = true
}

variable "install_monitoring" {
  type    = bool
  default = false
}

variable "install_monitoring_stack" {
  type        = bool
  default     = false
  description = "Install Prometheus, Grafana, and Loki (only needed once per cluster)"
}

variable "prometheus_namespace" {
  type    = string
  default = ""
  description = "Namespace where external Prometheus runs (for cross-namespace ServiceMonitors)"
}

variable "install_keda" {
  type    = bool
  default = false
}

variable "grafana_password" {
  type      = string
  sensitive = true
  default   = "admin"
}

variable "lb_ip" {
  type    = string
  default = ""
}

variable "env_prefix" {
  type    = string
  default = "prod"
}

variable "node_selector" {
  type    = map(string)
  default = {}
  description = "Node selector for workload pods (API, agents worker, DB, RabbitMQ)"
}

variable "scraper_node_selector" {
  type    = map(string)
  default = {}
  description = "Node selector for scrape worker pods"
}

variable "scrape_min_replicas" {
  type    = number
  default = 0
}

variable "postgres_host_path" {
  type        = string
  default     = ""
  description = "Host path for postgres data (e.g. Hetzner Volume mount). When set, uses hostPath instead of PVC."
}

# Namespace
module "namespace" {
  source = "../namespace"
  name   = var.namespace
}

# GHCR Pull Secret
resource "kubernetes_secret" "ghcr" {
  metadata {
    name      = "ghcr-credentials"
    namespace = module.namespace.name
  }

  type = "kubernetes.io/dockerconfigjson"

  data = {
    ".dockerconfigjson" = jsonencode({
      auths = {
        "ghcr.io" = {
          username = var.ghcr_username
          password = var.ghcr_token
          auth     = base64encode("${var.ghcr_username}:${var.ghcr_token}")
        }
      }
    })
  }
}

# Shared secret between session workers (Foxbridge) and the CDP gateway.
resource "random_password" "foxbridge_token" {
  length  = 40
  special = false
}

# ConfigMap
resource "kubernetes_config_map" "pipeline_config" {
  metadata {
    name      = "scrapeme-config"
    namespace = module.namespace.name
  }

  data = {
    ENV_NAME               = var.env_name
    LOG_LEVEL              = "INFO"
    APP_DB_HOST            = module.postgres.host
    APP_DB_PORT            = tostring(module.postgres.port)
    APP_DB_USERNAME        = "postgres"
    APP_DB_PASSWORD        = var.db_password
    APP_DB_DATABASE        = "scrapeme"
    APP_DB_SSL             = "false"
    RABBITMQ_HOST          = module.rabbitmq.host
    RABBITMQ_PORT          = tostring(module.rabbitmq.port)
    RABBITMQ_USERNAME      = "guest"
    RABBITMQ_PASSWORD      = var.rabbitmq_password
    RABBITMQ_VHOST         = "/"
    REDIS_HOST             = module.redis.host
    OPENROUTER_API_KEY     = var.openrouter_api_key
    CAPSOLVER_API_KEY      = var.capsolver_api_key
    CAPTCHA_TOKEN          = var.captcha_token
    PROXY_URL              = var.proxy_url
    PROXY_USERNAME         = var.proxy_username
    PROXY_PWD              = var.proxy_pwd
    CDP_URL                = var.cdp_url
    SENTRY_DSN             = var.sentry_dsn
    LOGFIRE_TOKEN          = var.logfire_token
    FOXBRIDGE_TOKEN        = random_password.foxbridge_token.result
    API_INTERNAL_URL       = "http://scrapeme-api"
    GATEWAY_PUBLIC_URL     = "ws://scrapeme-${var.env_prefix}-api.${var.lb_ip}.sslip.io"
  }
}

# PostgreSQL
module "postgres" {
  source        = "../postgres"
  namespace     = module.namespace.name
  db_name       = "scrapeme"
  db_password   = var.db_password
  node_selector = var.node_selector
  host_path     = var.postgres_host_path
}

# RabbitMQ
module "rabbitmq" {
  source            = "../rabbitmq"
  namespace         = module.namespace.name
  rabbitmq_password = var.rabbitmq_password
  node_selector     = var.node_selector
}

# Redis
module "redis" {
  source        = "../redis"
  namespace     = module.namespace.name
  node_selector = var.node_selector
}

# API
module "api" {
  source             = "../api"
  namespace          = module.namespace.name
  image              = var.image
  config_map_name    = kubernetes_config_map.pipeline_config.metadata[0].name
  image_pull_secret  = kubernetes_secret.ghcr.metadata[0].name
  node_selector      = var.node_selector
  install_monitoring = var.install_monitoring
}

# Admin Worker (tick orchestration + beat scheduler)
module "admin_worker" {
  source            = "../worker"
  namespace         = module.namespace.name
  image             = var.image
  name              = "admin"
  celery_app        = "app.pipeline.worker:agents_app"
  pool              = "threads"
  concurrency       = 50
  queues            = "admin"
  beat_enabled      = true
  config_map_name   = kubernetes_config_map.pipeline_config.metadata[0].name
  image_pull_secret = kubernetes_secret.ghcr.metadata[0].name
  cpu_request       = "1"
  cpu_limit         = "2"
  memory_request    = "1Gi"
  memory_limit      = "4Gi"
  node_selector      = var.node_selector
  install_monitoring = var.install_monitoring
}

# Agent Worker (LLM extractions)
module "agents_worker" {
  source             = "../worker"
  namespace          = module.namespace.name
  image              = var.image
  name               = "agents"
  celery_app         = "app.pipeline.worker:agents_app"
  pool               = "threads"
  concurrency        = 50
  replicas           = 0 # KEDA scales it up from the agent queue
  queues             = "agent"
  beat_enabled       = false
  config_map_name    = kubernetes_config_map.pipeline_config.metadata[0].name
  image_pull_secret  = kubernetes_secret.ghcr.metadata[0].name
  cpu_request        = "1"
  cpu_limit          = "2"
  memory_request     = "1Gi"
  memory_limit       = "3.5Gi"
  node_selector      = var.node_selector
  install_monitoring = var.install_monitoring
}

# Scrape Worker
module "scrape_worker" {
  source             = "../worker"
  namespace          = module.namespace.name
  image              = var.image
  name               = "scrape"
  celery_app         = "app.pipeline.worker:scraper_app"
  pool               = "prefork"
  concurrency        = 1
  replicas           = 0
  queues             = "scrape"
  beat_enabled       = false
  config_map_name    = kubernetes_config_map.pipeline_config.metadata[0].name
  image_pull_secret  = kubernetes_secret.ghcr.metadata[0].name
  cpu_request        = "2"
  cpu_limit          = "3"
  memory_request     = "2Gi"
  memory_limit       = "4.2Gi"
  node_selector      = var.scraper_node_selector
  install_monitoring = var.install_monitoring
}

# Session Worker (browser pods: Foxbridge + Camoufox, one context per session)
module "session_worker" {
  source             = "../worker"
  namespace          = module.namespace.name
  image              = var.image
  name               = "session"
  celery_app         = "app.pipeline.worker:sessions_app"
  pool               = "threads"
  concurrency        = 5
  queues             = "browser-session"
  beat_enabled       = false
  config_map_name    = kubernetes_config_map.pipeline_config.metadata[0].name
  image_pull_secret  = kubernetes_secret.ghcr.metadata[0].name
  cpu_request        = "1" # shares scraper nodes with zysk; bursts to the limit when idle
  cpu_limit          = "3"
  memory_request     = "2Gi"
  memory_limit       = "4Gi"
  node_selector      = var.scraper_node_selector
  install_monitoring = var.install_monitoring
  # The gateway reaches each pod's Foxbridge directly by IP.
  pod_ip_env = "CDP_SESSION_HOST"
}

# CDP Gateway
module "gateway" {
  source            = "../gateway"
  namespace         = module.namespace.name
  image             = var.image
  config_map_name   = kubernetes_config_map.pipeline_config.metadata[0].name
  image_pull_secret = kubernetes_secret.ghcr.metadata[0].name
  node_selector     = var.node_selector
}

# KEDA
module "keda" {
  source              = "../keda"
  namespace           = module.namespace.name
  install_operator    = var.install_keda
  rabbitmq_host       = module.rabbitmq.host
  rabbitmq_password   = var.rabbitmq_password
  scrape_min_replicas = var.scrape_min_replicas
}

# Monitoring Stack
module "monitoring_stack" {
  source           = "../monitoring-stack"
  namespace        = module.namespace.name
  install          = var.install_monitoring_stack
  grafana_password = var.grafana_password
}

# Monitoring Exporters
module "monitoring" {
  source               = "../monitoring"
  namespace            = module.namespace.name
  install              = var.install_monitoring
  rabbitmq_host        = module.rabbitmq.host
  rabbitmq_password    = var.rabbitmq_password
  node_selector        = var.node_selector
  prometheus_namespace  = var.prometheus_namespace
}

# Ingress
module "ingress" {
  source             = "../ingress"
  namespace          = module.namespace.name
  lb_ip              = var.lb_ip
  env_prefix         = var.env_prefix
  install_monitoring = var.install_monitoring
}

variable "namespace" {
  type = string
}

variable "install" {
  type    = bool
  default = false
}

variable "rabbitmq_host" {
  type = string
}

variable "rabbitmq_password" {
  type      = string
  sensitive = true
  default   = "guest"
}

variable "node_selector" {
  type    = map(string)
  default = {}
}

# RabbitMQ Exporter
resource "kubernetes_deployment" "rabbitmq_exporter" {
  count = var.install ? 1 : 0
  metadata {
    name      = "rabbitmq-exporter"
    namespace = var.namespace
    labels = {
      app = "rabbitmq-exporter"
    }
  }

  spec {
    replicas = 1

    selector {
      match_labels = {
        app = "rabbitmq-exporter"
      }
    }

    template {
      metadata {
        labels = {
          app = "rabbitmq-exporter"
        }
      }

      spec {
        node_selector = length(var.node_selector) > 0 ? var.node_selector : null

        container {
          name  = "rabbitmq-exporter"
          image = "kbudde/rabbitmq-exporter:latest"

          port {
            container_port = 9419
          }

          env {
            name  = "RABBIT_URL"
            value = "http://${var.rabbitmq_host}:15672"
          }

          env {
            name  = "RABBIT_USER"
            value = "guest"
          }

          env {
            name  = "RABBIT_PASSWORD"
            value = var.rabbitmq_password
          }

          resources {
            requests = {
              cpu    = "50m"
              memory = "64Mi"
            }
            limits = {
              cpu    = "200m"
              memory = "128Mi"
            }
          }
        }
      }
    }
  }
}

resource "kubernetes_service" "rabbitmq_exporter" {
  count = var.install ? 1 : 0
  metadata {
    name      = "rabbitmq-exporter"
    namespace = var.namespace
    labels = {
      app = "rabbitmq-exporter"
    }
  }

  spec {
    selector = {
      app = "rabbitmq-exporter"
    }

    port {
      port        = 9419
      target_port = 9419
      name        = "metrics"
    }

    type = "ClusterIP"
  }
}

# Celery Exporter — watches Celery events via RabbitMQ broker
resource "kubernetes_deployment" "celery_exporter" {
  count = var.install ? 1 : 0
  metadata {
    name      = "celery-exporter"
    namespace = var.namespace
    labels = {
      app = "celery-exporter"
    }
  }

  spec {
    replicas = 1

    selector {
      match_labels = {
        app = "celery-exporter"
      }
    }

    template {
      metadata {
        labels = {
          app = "celery-exporter"
        }
      }

      spec {
        node_selector = length(var.node_selector) > 0 ? var.node_selector : null

        container {
          name  = "celery-exporter"
          image = "danihodovic/celery-exporter:0.12.2"

          args = [
            "--broker-url=amqp://guest:${var.rabbitmq_password}@${var.rabbitmq_host}:5672/",
            "--buckets=0.5,1,2.5,5,10,30,60,120,300,600",
          ]

          port {
            container_port = 9808
          }

          resources {
            requests = {
              cpu    = "50m"
              memory = "64Mi"
            }
            limits = {
              cpu    = "200m"
              memory = "128Mi"
            }
          }
        }
      }
    }
  }
}

resource "kubernetes_service" "celery_exporter" {
  count = var.install ? 1 : 0
  metadata {
    name      = "celery-exporter"
    namespace = var.namespace
    labels = {
      app = "celery-exporter"
    }
  }

  spec {
    selector = {
      app = "celery-exporter"
    }

    port {
      port        = 9808
      target_port = 9808
      name        = "metrics"
    }

    type = "ClusterIP"
  }
}

resource "kubernetes_manifest" "celery_exporter_service_monitor" {
  count = var.install && var.prometheus_namespace != "" ? 1 : 0
  manifest = {
    apiVersion = "monitoring.coreos.com/v1"
    kind       = "ServiceMonitor"
    metadata = {
      name      = "scrapeme-celery-exporter"
      namespace = var.prometheus_namespace
      labels = {
        release = "monitoring"
      }
    }
    spec = {
      namespaceSelector = {
        matchNames = [var.namespace]
      }
      selector = {
        matchLabels = {
          app = "celery-exporter"
        }
      }
      endpoints = [{
        port     = "metrics"
        interval = "15s"
      }]
    }
  }
}

resource "kubernetes_manifest" "rabbitmq_exporter_service_monitor" {
  count = var.install ? 1 : 0
  manifest = {
    apiVersion = "monitoring.coreos.com/v1"
    kind       = "ServiceMonitor"
    metadata = {
      name      = "rabbitmq-exporter"
      namespace = var.namespace
      labels = {
        release = "monitoring"
      }
    }
    spec = {
      selector = {
        matchLabels = {
          app = "rabbitmq-exporter"
        }
      }
      endpoints = [{
        port     = "metrics"
        interval = "15s"
      }]
    }
  }
}

# Grafana dashboard ConfigMaps — picked up by Grafana sidecar (NAMESPACE=ALL)
resource "kubernetes_config_map" "celery_dashboard" {
  count = var.install ? 1 : 0

  metadata {
    name      = "scrapeme-dashboard-celery"
    namespace = var.namespace
    labels = {
      grafana_dashboard = "1"
    }
  }

  data = {
    "scrapeme-celery.json" = file("${path.module}/../monitoring-stack/dashboards/celery.json")
  }
}

resource "kubernetes_config_map" "scraper_dashboard" {
  count = var.install ? 1 : 0

  metadata {
    name      = "scrapeme-dashboard-scraper"
    namespace = var.namespace
    labels = {
      grafana_dashboard = "1"
    }
  }

  data = {
    "scrapeme-scraper.json" = file("${path.module}/../monitoring-stack/dashboards/scraper.json")
  }
}

# Cross-namespace ServiceMonitors — created in the Prometheus namespace
# so the operator discovers them without needing cross-namespace RBAC.
variable "prometheus_namespace" {
  type    = string
  default = ""
  description = "Namespace where Prometheus operator runs. When set, creates ServiceMonitors there for cross-namespace scraping."
}

resource "kubernetes_manifest" "worker_service_monitor" {
  for_each = var.prometheus_namespace != "" ? toset(["scrape", "agents", "admin"]) : toset([])

  manifest = {
    apiVersion = "monitoring.coreos.com/v1"
    kind       = "ServiceMonitor"
    metadata = {
      name      = "scrapeme-${each.key}"
      namespace = var.prometheus_namespace
      labels = {
        release = "monitoring"
      }
    }
    spec = {
      namespaceSelector = {
        matchNames = [var.namespace]
      }
      selector = {
        matchLabels = {
          app = "scrapeme-${each.key}"
        }
      }
      endpoints = [{
        port     = "metrics"
        interval = "15s"
      }]
    }
  }
}

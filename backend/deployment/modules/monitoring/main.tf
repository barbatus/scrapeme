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
          image = "kbudde/rabbitmq-exporter:v1.0.0-RC19"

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
  }

  spec {
    selector = {
      app = "rabbitmq-exporter"
    }

    port {
      port        = 9419
      target_port = 9419
    }

    type = "ClusterIP"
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
        port     = "9419"
        interval = "15s"
      }]
    }
  }
}

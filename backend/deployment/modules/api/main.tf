variable "namespace" {
  type = string
}

variable "image" {
  type = string
}

variable "replicas" {
  type    = number
  default = 1
}

variable "config_map_name" {
  type = string
}

variable "image_pull_secret" {
  type = string
}

resource "kubernetes_deployment" "api" {
  metadata {
    name      = "scrapeme-api"
    namespace = var.namespace
    labels = {
      app = "scrapeme-api"
    }
  }

  spec {
    replicas = var.replicas

    selector {
      match_labels = {
        app = "scrapeme-api"
      }
    }

    template {
      metadata {
        labels = {
          app = "scrapeme-api"
        }
      }

      spec {
        image_pull_secrets {
          name = var.image_pull_secret
        }

        container {
          name  = "api"
          image = var.image

          command = ["uvicorn", "app.server:app", "--host", "0.0.0.0", "--port", "8000"]

          port {
            container_port = 8000
          }

          env_from {
            config_map_ref {
              name = var.config_map_name
            }
          }

          resources {
            requests = {
              cpu    = "500m"
              memory = "512Mi"
            }
            limits = {
              cpu    = "500m"
              memory = "1536Mi"
            }
          }

          readiness_probe {
            http_get {
              path = "/healthz"
              port = 8000
            }
            initial_delay_seconds = 10
            period_seconds        = 10
          }
        }
      }
    }
  }
}

resource "kubernetes_service" "api" {
  metadata {
    name      = "scrapeme-api"
    namespace = var.namespace
  }

  spec {
    selector = {
      app = "scrapeme-api"
    }

    port {
      port        = 80
      target_port = 8000
    }

    type = "ClusterIP"
  }
}

resource "kubernetes_manifest" "api_service_monitor" {
  manifest = {
    apiVersion = "monitoring.coreos.com/v1"
    kind       = "ServiceMonitor"
    metadata = {
      name      = "scrapeme-api"
      namespace = var.namespace
      labels = {
        release = "monitoring"
      }
    }
    spec = {
      selector = {
        matchLabels = {
          app = "scrapeme-api"
        }
      }
      endpoints = [{
        port     = "80"
        path     = "/metrics"
        interval = "30s"
      }]
    }
  }
}

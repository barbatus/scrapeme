# CDP gateway — the public WebSocket entry to browser sessions.
# Authenticates each connection against the API, then relays it to the
# browser pod that holds the session. See app/gateway.py.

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

variable "node_selector" {
  type    = map(string)
  default = {}
}

resource "kubernetes_deployment" "gateway" {
  metadata {
    name      = "scrapeme-gateway"
    namespace = var.namespace
    labels = {
      app = "scrapeme-gateway"
    }
  }

  spec {
    replicas = var.replicas

    selector {
      match_labels = {
        app = "scrapeme-gateway"
      }
    }

    template {
      metadata {
        labels = {
          app = "scrapeme-gateway"
        }
      }

      spec {
        image_pull_secrets {
          name = var.image_pull_secret
        }

        node_selector = var.node_selector

        container {
          name              = "gateway"
          image             = var.image
          image_pull_policy = "Always"

          command = ["python", "-m", "app.gateway"]

          port {
            container_port = 9223
          }

          # Reads API_INTERNAL_URL and FOXBRIDGE_TOKEN.
          env_from {
            config_map_ref {
              name = var.config_map_name
            }
          }

          resources {
            requests = {
              cpu    = "100m"
              memory = "128Mi"
            }
            limits = {
              cpu    = "500m"
              memory = "512Mi"
            }
          }

          readiness_probe {
            tcp_socket {
              port = 9223
            }
            initial_delay_seconds = 3
            period_seconds        = 10
          }
        }
      }
    }
  }
}

resource "kubernetes_service" "gateway" {
  metadata {
    name      = "scrapeme-gateway"
    namespace = var.namespace
  }

  spec {
    selector = {
      app = "scrapeme-gateway"
    }

    port {
      port        = 9223
      target_port = 9223
    }

    type = "ClusterIP"
  }
}

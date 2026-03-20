variable "namespace" {
  type = string
}

variable "db_name" {
  type    = string
  default = "scrapeme"
}

variable "db_password" {
  type      = string
  sensitive = true
}

variable "storage_size" {
  type    = string
  default = "10Gi"
}

variable "node_selector" {
  type    = map(string)
  default = {}
}

resource "kubernetes_stateful_set" "postgres" {
  metadata {
    name      = "postgres"
    namespace = var.namespace
  }

  spec {
    service_name = "postgres"
    replicas     = 1

    selector {
      match_labels = {
        app = "postgres"
      }
    }

    template {
      metadata {
        labels = {
          app = "postgres"
        }
      }

      spec {
        node_selector = var.node_selector

        container {
          name  = "postgres"
          image = "postgres:15-alpine"

          port {
            container_port = 5432
          }

          env {
            name  = "POSTGRES_DB"
            value = var.db_name
          }

          env {
            name  = "POSTGRES_PASSWORD"
            value = var.db_password
          }

          env {
            name  = "PGDATA"
            value = "/var/lib/postgresql/data/pgdata"
          }

          resources {
            requests = {
              cpu    = "250m"
              memory = "512Mi"
            }
            limits = {
              cpu    = "1"
              memory = "2Gi"
            }
          }

          volume_mount {
            name       = "postgres-data"
            mount_path = "/var/lib/postgresql/data"
          }

          readiness_probe {
            exec {
              command = ["pg_isready", "-U", "postgres"]
            }
            initial_delay_seconds = 5
            period_seconds        = 5
          }
        }

        # When a host_path is provided, use it directly instead of the VCT
        dynamic "volume" {
          for_each = var.host_path != "" ? [1] : []
          content {
            name = "postgres-data"
            host_path {
              path = var.host_path
              type = "DirectoryOrCreate"
            }
          }
        }
      }
    }

    # Only use a volume_claim_template when no host_path is set
    dynamic "volume_claim_template" {
      for_each = var.host_path == "" ? [1] : []
      content {
        metadata {
          name = "postgres-data"
        }

        spec {
          access_modes       = ["ReadWriteOnce"]
          storage_class_name = "local-path"

          resources {
            requests = {
              storage = var.storage_size
            }
          }
        }
      }
    }
  }
}

resource "kubernetes_service" "postgres" {
  metadata {
    name      = "postgres"
    namespace = var.namespace
  }

  spec {
    selector = {
      app = "postgres"
    }

    port {
      port        = 5432
      target_port = 5432
    }

    type = "ClusterIP"
  }
}

variable "host_path" {
  type        = string
  default     = ""
  description = "Host path for postgres data (e.g. Hetzner Volume mount). When set, uses hostPath instead of PVC."
}

output "host" {
  value = "postgres.${var.namespace}.svc.cluster.local"
}

output "port" {
  value = 5432
}

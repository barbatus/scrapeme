variable "namespace" {
  type = string
}

variable "image" {
  type = string
}

variable "name" {
  type = string
}

variable "celery_app" {
  type = string
}

variable "pool" {
  type    = string
  default = "threads"
}

variable "concurrency" {
  type    = number
  default = 50
}

variable "queues" {
  type    = string
  default = "agent,admin"
}

variable "beat_enabled" {
  type    = bool
  default = false
}

variable "config_map_name" {
  type = string
}

variable "image_pull_secret" {
  type = string
}

variable "cpu_request" {
  type    = string
  default = "500m"
}

variable "cpu_limit" {
  type    = string
  default = "1"
}

variable "memory_request" {
  type    = string
  default = "1Gi"
}

variable "memory_limit" {
  type    = string
  default = "3Gi"
}

variable "replicas" {
  type    = number
  default = 1
}

variable "node_selector" {
  type    = map(string)
  default = {}
}

variable "install_monitoring" {
  type    = bool
  default = false
}

variable "pod_ip_env" {
  type        = string
  default     = ""
  description = "If set, expose the pod's IP in this env var (session workers register it as their CDP address)"
}

locals {
  beat_flag = var.beat_enabled ? "-B" : ""
  command = [
    "celery", "-A", var.celery_app, "worker",
    "--pool=${var.pool}", "--concurrency=${var.concurrency}",
    "-Q", var.queues, "-n", "${var.name}@%%h",
    "--loglevel=info",
  ]
  full_command = var.beat_enabled ? concat(local.command, ["-B"]) : local.command
}

resource "kubernetes_deployment" "worker" {
  metadata {
    name      = "scrapeme-${var.name}"
    namespace = var.namespace
    labels = {
      app = "scrapeme-${var.name}"
    }
  }

  spec {
    replicas = var.replicas

    selector {
      match_labels = {
        app = "scrapeme-${var.name}"
      }
    }

    template {
      metadata {
        labels = {
          app = "scrapeme-${var.name}"
        }
      }

      spec {
        image_pull_secrets {
          name = var.image_pull_secret
        }

        node_selector                 = var.node_selector
        termination_grace_period_seconds = 90

        container {
          name              = var.name
          image             = var.image
          image_pull_policy = "Always"
          command           = local.full_command

          port {
            container_port = 9090
            name           = "metrics"
          }

          env_from {
            config_map_ref {
              name = var.config_map_name
            }
          }

          dynamic "env" {
            for_each = var.pool == "prefork" ? [1] : []
            content {
              name  = "PROMETHEUS_MULTIPROC_DIR"
              value = "/tmp/prometheus_multiproc"
            }
          }

          dynamic "env" {
            for_each = var.pod_ip_env != "" ? [1] : []
            content {
              name = var.pod_ip_env
              value_from {
                field_ref {
                  field_path = "status.podIP"
                }
              }
            }
          }

          resources {
            requests = {
              cpu    = var.cpu_request
              memory = var.memory_request
            }
            limits = {
              cpu    = var.cpu_limit
              memory = var.memory_limit
            }
          }

          dynamic "volume_mount" {
            for_each = var.pool == "prefork" ? [1] : []
            content {
              name       = "prometheus-multiproc"
              mount_path = "/tmp/prometheus_multiproc"
            }
          }
        }

        dynamic "volume" {
          for_each = var.pool == "prefork" ? [1] : []
          content {
            name = "prometheus-multiproc"
            empty_dir {}
          }
        }
      }
    }
  }
}

resource "kubernetes_service" "worker" {
  metadata {
    name      = "scrapeme-${var.name}"
    namespace = var.namespace
    labels = {
      app = "scrapeme-${var.name}"
    }
  }

  spec {
    selector = {
      app = "scrapeme-${var.name}"
    }

    port {
      port        = 9090
      target_port = 9090
      name        = "metrics"
    }

    type = "ClusterIP"
  }
}


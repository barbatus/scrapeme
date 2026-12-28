variable "namespace" {
  type = string
}

variable "lb_ip" {
  type = string
}

variable "env_prefix" {
  type    = string
  default = "prod"
}

variable "install_monitoring" {
  type    = bool
  default = false
}

resource "kubernetes_ingress_v1" "api" {
  metadata {
    name      = "scrapeme-api-ingress"
    namespace = var.namespace
    annotations = {
      "nginx.ingress.kubernetes.io/proxy-body-size"    = "10m"
      "nginx.ingress.kubernetes.io/proxy-read-timeout"  = "3600"
      "nginx.ingress.kubernetes.io/proxy-send-timeout"  = "3600"
      "nginx.ingress.kubernetes.io/proxy-connect-timeout" = "60"
    }
  }

  spec {
    ingress_class_name = "nginx"

    rule {
      host = "scrapeme-${var.env_prefix}-api.${var.lb_ip}.sslip.io"

      http {
        # Browser-session WebSockets go to the CDP gateway, not the API.
        path {
          path      = "/sessions/"
          path_type = "Prefix"

          backend {
            service {
              name = "scrapeme-gateway"
              port {
                number = 9223
              }
            }
          }
        }

        path {
          path      = "/"
          path_type = "Prefix"

          backend {
            service {
              name = "scrapeme-api"
              port {
                number = 80
              }
            }
          }
        }
      }
    }
  }
}

resource "kubernetes_ingress_v1" "grafana" {
  count = var.install_monitoring ? 1 : 0

  metadata {
    name      = "scrapeme-grafana-ingress"
    namespace = var.namespace
  }

  spec {
    ingress_class_name = "nginx"

    rule {
      host = "scrapeme-grafana.${var.lb_ip}.sslip.io"

      http {
        path {
          path      = "/"
          path_type = "Prefix"

          backend {
            service {
              name = "monitoring-grafana"
              port {
                number = 80
              }
            }
          }
        }
      }
    }
  }
}

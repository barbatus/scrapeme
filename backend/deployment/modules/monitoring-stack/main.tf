variable "namespace" {
  type = string
}

variable "grafana_password" {
  type      = string
  sensitive = true
  default   = "admin"
}

variable "install" {
  type    = bool
  default = false
}

resource "helm_release" "prometheus_stack" {
  count = var.install ? 1 : 0

  name             = "monitoring"
  namespace        = var.namespace
  create_namespace = true
  repository       = "https://prometheus-community.github.io/helm-charts"
  chart            = "kube-prometheus-stack"
  version          = "67.4.0"

  values = [yamlencode({
    prometheus = {
      prometheusSpec = {
        retention = "15d"
        storageSpec = {
          volumeClaimTemplate = {
            spec = {
              accessModes = ["ReadWriteOnce"]
              resources = {
                requests = {
                  storage = "10Gi"
                }
              }
            }
          }
        }
        resources = {
          requests = {
            cpu    = "200m"
            memory = "512Mi"
          }
          limits = {
            cpu    = "1"
            memory = "1Gi"
          }
        }
        serviceMonitorSelectorNilUsesHelmValues = false
        podMonitorSelectorNilUsesHelmValues     = false
      }
    }

    grafana = {
      adminPassword = var.grafana_password
      resources = {
        requests = {
          cpu    = "100m"
          memory = "256Mi"
        }
        limits = {
          cpu    = "500m"
          memory = "512Mi"
        }
      }
      sidecar = {
        dashboards = {
          enabled = true
          label   = "grafana_dashboard"
        }
        datasources = {
          enabled = true
        }
      }
      additionalDataSources = [{
        name   = "Loki"
        type   = "loki"
        url    = "http://loki.${var.namespace}.svc.cluster.local:3100"
        access = "proxy"
      }]
    }

    alertmanager = {
      enabled = false
    }
  })]
}

resource "helm_release" "loki" {
  count = var.install ? 1 : 0

  name             = "loki"
  namespace        = var.namespace
  create_namespace = true
  repository       = "https://grafana.github.io/helm-charts"
  chart            = "loki"
  version          = "6.28.0"

  values = [yamlencode({
    deploymentMode = "SingleBinary"
    loki = {
      auth_enabled = false
      commonConfig = {
        replication_factor = 1
      }
      storage = {
        type = "filesystem"
      }
      limits_config = {
        retention_period = "168h"
      }
    }
    singleBinary = {
      replicas = 1
      persistence = {
        size = "2Gi"
      }
    }
    read  = { replicas = 0 }
    write = { replicas = 0 }
    backend = { replicas = 0 }
  })]
}

resource "helm_release" "promtail" {
  count = var.install ? 1 : 0

  name             = "promtail"
  namespace        = var.namespace
  create_namespace = true
  repository       = "https://grafana.github.io/helm-charts"
  chart            = "promtail"
  version          = "6.16.6"

  values = [yamlencode({
    config = {
      clients = [{
        url = "http://loki.${var.namespace}.svc.cluster.local:3100/loki/api/v1/push"
      }]
      snippets = {
        scrapeConfigs = <<-EOF
          - job_name: kubernetes-pods
            kubernetes_sd_configs:
              - role: pod
                namespaces:
                  names:
                    - scrapeme
                    - scrapeme-staging
            pipeline_stages:
              - docker: {}
            relabel_configs:
              - source_labels: [__meta_kubernetes_pod_label_app]
                target_label: app
              - source_labels: [__meta_kubernetes_namespace]
                target_label: namespace
        EOF
      }
    }
  })]
}

# Grafana dashboards
resource "kubernetes_config_map" "celery_dashboard" {
  count = var.install ? 1 : 0

  metadata {
    name      = "grafana-dashboard-celery"
    namespace = var.namespace
    labels = {
      grafana_dashboard = "1"
    }
  }

  data = {
    "celery.json" = file("${path.module}/dashboards/celery.json")
  }
}

resource "kubernetes_config_map" "logs_dashboard" {
  count = var.install ? 1 : 0

  metadata {
    name      = "grafana-dashboard-logs"
    namespace = var.namespace
    labels = {
      grafana_dashboard = "1"
    }
  }

  data = {
    "scrapeme-logs.json" = file("${path.module}/dashboards/scrapeme-logs.json")
  }
}

resource "kubernetes_config_map" "scraper_dashboard" {
  count = var.install ? 1 : 0

  metadata {
    name      = "grafana-dashboard-scraper"
    namespace = var.namespace
    labels = {
      grafana_dashboard = "1"
    }
  }

  data = {
    "scraper.json" = file("${path.module}/dashboards/scraper.json")
  }
}

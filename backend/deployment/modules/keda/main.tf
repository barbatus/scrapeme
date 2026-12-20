variable "namespace" {
  type = string
}

variable "install_operator" {
  type    = bool
  default = false
}

variable "rabbitmq_host" {
  type = string
}

variable "rabbitmq_username" {
  type    = string
  default = "guest"
}

variable "rabbitmq_password" {
  type      = string
  sensitive = true
  default   = "guest"
}

variable "scrape_min_replicas" {
  type    = number
  default = 0
}

resource "helm_release" "keda" {
  count = var.install_operator ? 1 : 0

  name             = "keda"
  namespace        = "keda"
  create_namespace = true
  repository       = "https://kedacore.github.io/charts"
  chart            = "keda"
  version          = "2.16.1"

  set {
    name  = "resources.operator.requests.cpu"
    value = "100m"
  }

  set {
    name  = "resources.operator.requests.memory"
    value = "128Mi"
  }
}

resource "kubernetes_manifest" "agents_scaled_object" {
  manifest = {
    apiVersion = "keda.sh/v1alpha1"
    kind       = "ScaledObject"
    metadata = {
      name      = "scrapeme-agents"
      namespace = var.namespace
    }
    spec = {
      scaleTargetRef = {
        name = "scrapeme-agents"
      }
      minReplicaCount = 0
      maxReplicaCount = 4
      pollingInterval = 5
      cooldownPeriod  = 600
      triggers = [{
        type = "rabbitmq"
        metadata = {
          protocol    = "amqp"
          queueName   = "agent"
          mode        = "QueueLength"
          value       = "70"
          host        = "amqp://${var.rabbitmq_username}:${var.rabbitmq_password}@${var.rabbitmq_host}:5672/"
        }
      }]
    }
  }
}

resource "kubernetes_manifest" "scrape_scaled_object" {
  manifest = {
    apiVersion = "keda.sh/v1alpha1"
    kind       = "ScaledObject"
    metadata = {
      name      = "scrapeme-scrape"
      namespace = var.namespace
    }
    spec = {
      scaleTargetRef = {
        name = "scrapeme-scrape"
      }
      minReplicaCount = var.scrape_min_replicas
      maxReplicaCount = 8
      pollingInterval = 5
      cooldownPeriod  = 1200
      advanced = {
        horizontalPodAutoscalerConfig = {
          behavior = {
            scaleDown = {
              stabilizationWindowSeconds = 300
              policies = [{
                type          = "Pods"
                value         = 1
                periodSeconds = 60
              }]
            }
          }
        }
      }
      triggers = [{
        type = "rabbitmq"
        metadata = {
          protocol    = "amqp"
          queueName   = "scrape"
          mode        = "QueueLength"
          value       = "2"
          host        = "amqp://${var.rabbitmq_username}:${var.rabbitmq_password}@${var.rabbitmq_host}:5672/"
        }
      }]
    }
  }
}

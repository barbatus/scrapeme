variable "install" {
  type    = bool
  default = false
}

variable "http_nodeport" {
  type    = number
  default = 30080
}

variable "https_nodeport" {
  type    = number
  default = 30443
}

resource "helm_release" "ingress_nginx" {
  count = var.install ? 1 : 0

  name             = "ingress-nginx"
  namespace        = "ingress-nginx"
  create_namespace = true
  repository       = "https://kubernetes.github.io/ingress-nginx"
  chart            = "ingress-nginx"
  version          = "4.12.1"

  set {
    name  = "controller.service.type"
    value = "NodePort"
  }

  set {
    name  = "controller.service.nodePorts.http"
    value = var.http_nodeport
  }

  set {
    name  = "controller.service.nodePorts.https"
    value = var.https_nodeport
  }

  set {
    name  = "controller.resources.requests.cpu"
    value = "100m"
  }

  set {
    name  = "controller.resources.requests.memory"
    value = "128Mi"
  }

  set {
    name  = "controller.resources.limits.cpu"
    value = "500m"
  }

  set {
    name  = "controller.resources.limits.memory"
    value = "256Mi"
  }
}

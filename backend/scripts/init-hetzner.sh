#!/usr/bin/env bash
set -euo pipefail

TF_DIR="deployment/environments/hetzner"

echo "=== ScrapeMe Hetzner Initialization ==="

# Pre-flight checks
for cmd in terraform kubectl docker ssh; do
  if ! command -v "$cmd" &>/dev/null; then
    echo "ERROR: $cmd is required but not found"
    exit 1
  fi
done

if ! ssh-add -l &>/dev/null; then
  echo "ERROR: No SSH keys loaded. Run: ssh-add"
  exit 1
fi

if [ ! -f "$TF_DIR/terraform.tfvars" ]; then
  echo "ERROR: $TF_DIR/terraform.tfvars not found. Copy from terraform.tfvars.example"
  exit 1
fi

# Stage 1: Terraform init
echo "--- Stage 1: Terraform init ---"
cd "$TF_DIR"
terraform init

# Stage 2: Infrastructure (servers, network, k3s)
echo "--- Stage 2: Infrastructure ---"
terraform apply -target=hcloud_network.vpc \
  -target=hcloud_network_subnet.subnet \
  -target=hcloud_ssh_key.default \
  -target=hcloud_firewall.k3s \
  -target=hcloud_server.master \
  -target=hcloud_server.workload \
  -target=null_resource.k3s_master \
  -target=data.external.k3s_token \
  -target=null_resource.k3s_agent_workload \
  -target=null_resource.kubeconfig \
  -auto-approve

# Stage 3: Load Balancer
echo "--- Stage 3: Load Balancer ---"
terraform apply -target=hcloud_load_balancer.lb \
  -target=hcloud_load_balancer_network.lb_network \
  -target=hcloud_load_balancer_service.http \
  -target=hcloud_load_balancer_target.master \
  -target=hcloud_load_balancer_target.workload \
  -auto-approve

# Stage 4: Ingress Controller
echo "--- Stage 4: Ingress Controller ---"
terraform apply -target=module.ingress_controller -auto-approve

# Stage 5: Application stacks (staging + production)
echo "--- Stage 5: Application Stacks ---"
terraform apply -auto-approve

# Stage 6: Verify
echo "--- Stage 6: Verification ---"
export KUBECONFIG="./kubeconfig.yaml"
kubectl get nodes
kubectl get pods -n scrapeme-staging
kubectl get pods -n scrapeme

LB_IP=$(terraform output -raw lb_ip)
echo ""
echo "=== Deployment Complete ==="
echo "Staging API:  http://scrapeme-staging-api.${LB_IP}.sslip.io"
echo "Prod API:     http://scrapeme-prod-api.${LB_IP}.sslip.io"
echo "Grafana:      http://scrapeme-grafana.${LB_IP}.sslip.io"

#!/usr/bin/env bash
set -euo pipefail

ENVIRONMENT="${1:-staging}"
TF_DIR="deployment/environments/hetzner"
GHCR_USER="${GHCR_USER:?GHCR_USER env var required}"
IMAGE="ghcr.io/${GHCR_USER}/scrapeme:latest"

echo "=== Deploying ScrapeMe to Hetzner (${ENVIRONMENT}) ==="
echo "Image: ${IMAGE}"

# Build and push
echo "--- Building Docker image ---"
docker buildx build --platform linux/amd64 -t "${IMAGE}" --push .

# Set namespace
if [ "$ENVIRONMENT" = "production" ]; then
  NAMESPACE="scrapeme"
else
  NAMESPACE="scrapeme-staging"
fi

KUBECONFIG_PATH="$(cd "${TF_DIR}" && grep kubeconfig_path terraform.tfvars 2>/dev/null | sed 's/.*= *"\(.*\)"/\1/')"
export KUBECONFIG="${KUBECONFIG_PATH}"

# Restart API and run migrations
echo "--- Restarting API ---"
kubectl -n "${NAMESPACE}" rollout restart deployment/scrapeme-api
kubectl -n "${NAMESPACE}" rollout status deployment/scrapeme-api --timeout=180s

echo "--- Running migrations ---"
kubectl -n "${NAMESPACE}" exec deploy/scrapeme-api -- alembic upgrade head

# Restart workers
echo "--- Restarting workers ---"
kubectl -n "${NAMESPACE}" rollout restart deployment/scrapeme-admin deployment/scrapeme-agents deployment/scrapeme-scrape
kubectl -n "${NAMESPACE}" rollout status deployment/scrapeme-admin --timeout=180s
kubectl -n "${NAMESPACE}" rollout status deployment/scrapeme-agents --timeout=180s
kubectl -n "${NAMESPACE}" rollout status deployment/scrapeme-scrape --timeout=180s

echo "--- Deployment complete ---"
kubectl -n "${NAMESPACE}" get pods

LB_IP=$(cd "${TF_DIR}" && terraform output -raw lb_ip 2>/dev/null || echo "UNKNOWN")
PREFIX=$([ "$ENVIRONMENT" = "production" ] && echo "prod" || echo "staging")
echo ""
echo "API: http://scrapeme-${PREFIX}-api.${LB_IP}.sslip.io"

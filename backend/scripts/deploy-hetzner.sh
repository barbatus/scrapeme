#!/usr/bin/env bash
set -euo pipefail

ENVIRONMENT="${1:-staging}"
TF_DIR="deployment/environments/hetzner"
GHCR_USER="${GHCR_USER:?GHCR_USER env var required}"
IMAGE_TAG="$(git rev-parse --short HEAD 2>/dev/null || date +%s)"
IMAGE="ghcr.io/${GHCR_USER}/scrapeme:${IMAGE_TAG}"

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

export KUBECONFIG="${TF_DIR}/kubeconfig.yaml"

# Restart API for migrations
echo "--- Running migrations ---"
kubectl -n "${NAMESPACE}" set image deployment/scrapeme-api api="${IMAGE}"
kubectl -n "${NAMESPACE}" rollout status deployment/scrapeme-api --timeout=180s

API_POD=$(kubectl -n "${NAMESPACE}" get pods -l app=scrapeme-api -o jsonpath='{.items[0].metadata.name}')
kubectl -n "${NAMESPACE}" exec "${API_POD}" -- alembic upgrade head

# Update workers
echo "--- Updating workers ---"
kubectl -n "${NAMESPACE}" set image deployment/scrapeme-agents agents="${IMAGE}"
kubectl -n "${NAMESPACE}" set image deployment/scrapeme-scrape scrape="${IMAGE}"

# Wait for rollouts
kubectl -n "${NAMESPACE}" rollout status deployment/scrapeme-agents --timeout=180s
kubectl -n "${NAMESPACE}" rollout status deployment/scrapeme-scrape --timeout=180s

echo "--- Deployment complete ---"
kubectl -n "${NAMESPACE}" get pods

LB_IP=$(cd "${TF_DIR}" && terraform output -raw lb_ip 2>/dev/null || echo "UNKNOWN")
PREFIX=$([ "$ENVIRONMENT" = "production" ] && echo "prod" || echo "staging")
echo ""
echo "API: http://scrapeme-${PREFIX}-api.${LB_IP}.sslip.io"

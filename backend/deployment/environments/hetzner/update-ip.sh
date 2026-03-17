#!/usr/bin/env bash
set -euo pipefail

CURRENT_IP=$(curl -s https://api.ipify.org)
echo "Current IP: $CURRENT_IP"

terraform apply -target=hcloud_firewall.k3s \
  -var="allowed_ips=[\"${CURRENT_IP}/32\"]" \
  -auto-approve

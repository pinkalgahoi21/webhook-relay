#!/usr/bin/env bash
set -euo pipefail

# Usage: ./scripts/build-and-push.sh <registry_user> [tag]
# Example: ./scripts/build-and-push.sh mydockerhubuser v1.0.0

if [ -z "${1:-}" ]; then
  echo "Error: Registry username or namespace required."
  echo "Usage: $0 <registry_user> [tag]"
  exit 1
fi

REGISTRY_USER="$1"
TAG="${2:-latest}"

API_IMAGE="${REGISTRY_USER}/webhook-relay-api:${TAG}"
FRONTEND_IMAGE="${REGISTRY_USER}/webhook-relay-frontend:${TAG}"

echo "=========================================================="
echo " Building & Pushing Webhook Relay Images"
echo " Registry: ${REGISTRY_USER} | Tag: ${TAG}"
echo "=========================================================="

echo -e "\n[1/4] Building Backend Image: ${API_IMAGE}..."
docker build -t "${API_IMAGE}" ./webhook-relay

echo -e "\n[2/4] Building Frontend Image: ${FRONTEND_IMAGE}..."
docker build -t "${FRONTEND_IMAGE}" ./frontend

echo -e "\n[3/4] Pushing Backend Image: ${API_IMAGE}..."
docker push "${API_IMAGE}"

echo -e "\n[4/4] Pushing Frontend Image: ${FRONTEND_IMAGE}..."
docker push "${FRONTEND_IMAGE}"

echo -e "\n Images successfully built and published!"
echo "Backend:  ${API_IMAGE}"
echo "Frontend: ${FRONTEND_IMAGE}"
echo "On your server, set API_IMAGE and WORKER_IMAGE to ${API_IMAGE}, and FRONTEND_IMAGE to ${FRONTEND_IMAGE} in .env and run:"
echo "docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d"


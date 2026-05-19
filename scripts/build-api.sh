#!/bin/bash
# Build API service container image
# Usage: ./scripts/build-api.sh [registry/image:tag]

set -e

IMAGE_NAME="${1:-mc-api:latest}"

echo "=== Building API Service Image ==="
echo "Image: $IMAGE_NAME"

docker build -t "$IMAGE_NAME" api/

echo ""
echo "=== API Image Built ==="
echo "Image: $IMAGE_NAME"
echo ""
echo "To push to your registry:"
echo "  docker push $IMAGE_NAME"

#!/bin/bash
# Build Minecraft server container image
# Usage: ./scripts/build-server.sh [registry/image:tag]

set -e

IMAGE_NAME="${1:-mc-server:latest}"

echo "=== Building Minecraft Server Image ==="
echo "Image: $IMAGE_NAME"

docker build -t "$IMAGE_NAME" -f server-container/Dockerfile.mc-server server-container/

echo ""
echo "=== Image Built ==="
echo "Image: $IMAGE_NAME"
echo ""
echo "To push to your registry:"
echo "  docker push $IMAGE_NAME"

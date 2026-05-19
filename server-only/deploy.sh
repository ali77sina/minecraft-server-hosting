#!/bin/bash
# Deploy/Update the Minecraft Server-Only Service
# Run from /opt/minecraft-servers

set -e

echo "Deploying Minecraft Server-Only Service..."

# Pull latest changes (if using git)
# git pull origin main

# Build images
echo "Building Docker images..."
docker compose build

# Stop and remove old containers (preserving data)
echo "Stopping existing containers..."
docker compose down

# Start new containers
echo "Starting containers..."
docker compose up -d

# Show status
echo ""
echo "Deployment complete!"
docker compose ps

echo ""
echo "View logs with: docker compose logs -f"


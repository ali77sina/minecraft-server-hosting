#!/bin/bash
# VM Setup Script for Minecraft Server-Only Service
# Run this on a fresh Ubuntu 22.04 VM

set -e

echo "=========================================="
echo "Minecraft Server-Only Service Setup"
echo "=========================================="

# Update system
echo "[1/7] Updating system packages..."
sudo apt-get update
sudo apt-get upgrade -y

# Install Docker
echo "[2/7] Installing Docker..."
sudo apt-get install -y \
    ca-certificates \
    curl \
    gnupg \
    lsb-release

sudo mkdir -p /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg

echo \
  "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu \
  $(lsb_release -cs) stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin

# Add current user to docker group
sudo usermod -aG docker $USER

# Install Google Cloud SDK (for GCS access)
echo "[3/7] Installing Google Cloud SDK..."
curl https://packages.cloud.google.com/apt/doc/apt-key.gpg | sudo gpg --dearmor -o /usr/share/keyrings/cloud.google.gpg
echo "deb [signed-by=/usr/share/keyrings/cloud.google.gpg] https://packages.cloud.google.com/apt cloud-sdk main" | sudo tee -a /etc/apt/sources.list.d/google-cloud-sdk.list
sudo apt-get update
sudo apt-get install -y google-cloud-sdk

# Install Node.js (for Claude Code CLI)
echo "[4/7] Installing Node.js..."
curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
sudo apt-get install -y nodejs

# Install Claude Code CLI
echo "[5/7] Installing Claude Code CLI..."
npm install -g @anthropic-ai/claude-code || echo "Claude Code CLI install may need manual setup"

# Create directory structure
echo "[6/7] Creating directory structure..."
sudo mkdir -p /opt/minecraft-servers
sudo mkdir -p /data/projects
sudo chown -R $USER:$USER /opt/minecraft-servers
sudo chown -R $USER:$USER /data

# Clone/copy service files
echo "[7/7] Setting up service..."
cd /opt/minecraft-servers

# Copy docker files (you'll need to do this manually or via git clone)
echo ""
echo "=========================================="
echo "Setup Complete!"
echo "=========================================="
echo ""
echo "Next steps:"
echo "1. Copy the server_only_service/docker/* files to /opt/minecraft-servers/"
echo "2. Create .env file with your configuration"
echo "3. Run: docker compose up -d"
echo ""
echo "Required .env variables:"
echo "  ANTHROPIC_BASE_URL=http://10.128.0.118:4000"
echo "  ANTHROPIC_API_KEY=sk-minecraft-ai-2026"
echo "  GCS_BUCKET=gs://minecraft-ai-projects-1770543823"
echo "  SUPABASE_URL=https://ximaifnuynbswxtnpiid.supabase.co"
echo "  SUPABASE_SERVICE_KEY=your-service-key"
echo "  DOMAIN=servers.orcaengine.ai"
echo ""
echo "Don't forget to:"
echo "- Configure GCP firewall for ports 80, 443, 25565-25600"
echo "- Set up DNS A record pointing to this VM"
echo "- Authenticate with GCP: gcloud auth application-default login"


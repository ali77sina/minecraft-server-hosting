#!/bin/bash
# Test script for Minecraft Server-Only Service
# Run this after docker compose up to verify everything works

set -e

API_HOST="${API_HOST:-localhost:5000}"
MINECRAFT_HOST="${MINECRAFT_HOST:-localhost:25565}"

echo "=========================================="
echo "Testing Minecraft Server-Only Service"
echo "=========================================="
echo ""

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

pass() { echo -e "${GREEN}✓ PASS${NC}: $1"; }
fail() { echo -e "${RED}✗ FAIL${NC}: $1"; exit 1; }
warn() { echo -e "${YELLOW}⚠ WARN${NC}: $1"; }

# Test 1: Check Docker containers are running
echo "[1/6] Checking Docker containers..."
if docker ps | grep -q "minecraft-server"; then
    pass "Minecraft server container is running"
else
    fail "Minecraft server container is NOT running"
fi

if docker ps | grep -q "claude-api"; then
    pass "Claude API container is running"
else
    fail "Claude API container is NOT running"
fi

# Test 2: Check API health endpoint
echo ""
echo "[2/6] Testing API health endpoint..."
HEALTH_RESPONSE=$(curl -s -o /dev/null -w "%{http_code}" "http://${API_HOST}/api/health" 2>/dev/null || echo "000")
if [ "$HEALTH_RESPONSE" = "200" ]; then
    pass "API health endpoint responds (HTTP 200)"
else
    fail "API health endpoint failed (HTTP $HEALTH_RESPONSE)"
fi

# Test 3: Check Minecraft server files exist
echo ""
echo "[3/6] Checking Minecraft server base files..."
MC_FILES=$(docker exec minecraft-server ls -la /home/minecraft/server/ 2>/dev/null || echo "ERROR")
if echo "$MC_FILES" | grep -q "fabric-server-launch.jar"; then
    pass "fabric-server-launch.jar exists"
else
    fail "fabric-server-launch.jar NOT found"
fi

if echo "$MC_FILES" | grep -q "server.properties"; then
    pass "server.properties exists"
else
    fail "server.properties NOT found"
fi

if echo "$MC_FILES" | grep -q "eula.txt"; then
    pass "eula.txt exists"
else
    fail "eula.txt NOT found"
fi

# Check mods folder
MODS=$(docker exec minecraft-server ls -la /home/minecraft/server/mods/ 2>/dev/null || echo "ERROR")
if echo "$MODS" | grep -q "fabric-api"; then
    pass "Fabric API mod installed"
else
    warn "Fabric API mod may not be installed (check manually)"
fi

# Test 4: Check CLAUDE.md exists for Claude Code context
echo ""
echo "[4/6] Checking Claude Code configuration..."
CLAUDE_MD=$(docker exec minecraft-server cat /home/minecraft/project/CLAUDE.md 2>/dev/null || echo "ERROR")
if echo "$CLAUDE_MD" | grep -q "Minecraft Server Project"; then
    pass "CLAUDE.md context file exists"
else
    fail "CLAUDE.md NOT found"
fi

# Check symlinks
SYMLINKS=$(docker exec minecraft-server ls -la /home/minecraft/project/ 2>/dev/null || echo "ERROR")
if echo "$SYMLINKS" | grep -q "mods ->"; then
    pass "Symlinks configured correctly"
else
    warn "Symlinks may not be configured"
fi

# Test 5: Test Claude API chat endpoint (without actual LiteLLM call)
echo ""
echo "[5/6] Testing Claude API chat endpoint structure..."
CHAT_RESPONSE=$(curl -s -X POST "http://${API_HOST}/api/chat/stream" \
    -H "Content-Type: application/json" \
    -d '{"message": "test", "user_id": "test-user", "project_id": "test-project", "conversation_id": "test-conv"}' \
    --max-time 5 2>/dev/null || echo "TIMEOUT")

if [ "$CHAT_RESPONSE" = "TIMEOUT" ]; then
    warn "Chat endpoint timed out (may need LiteLLM proxy)"
elif echo "$CHAT_RESPONSE" | grep -q "error"; then
    warn "Chat endpoint returned error (check LiteLLM proxy connection)"
else
    pass "Chat endpoint accepts requests"
fi

# Test 6: Check Minecraft server port is listening
echo ""
echo "[6/6] Checking Minecraft server port..."
# Give the server time to start if it just launched
sleep 2

MC_PORT=$(docker exec minecraft-server sh -c "netstat -tlnp 2>/dev/null | grep 25565" || echo "")
if [ -n "$MC_PORT" ]; then
    pass "Minecraft server listening on port 25565"
else
    # Check if server is still starting
    MC_SCREEN=$(docker exec minecraft-server screen -list 2>/dev/null || echo "")
    if echo "$MC_SCREEN" | grep -q "minecraft"; then
        warn "Minecraft server screen exists but port not yet listening (server may still be starting)"
    else
        fail "Minecraft server is NOT running"
    fi
fi

# Summary
echo ""
echo "=========================================="
echo "Test Summary"
echo "=========================================="
echo ""
echo "To test external Minecraft client connection:"
echo "  1. Get your VM's external IP: curl ifconfig.me"
echo "  2. In Minecraft client, add server: <external-ip>:25565"
echo ""
echo "To test Claude Code chat:"
echo "  curl -X POST http://${API_HOST}/api/chat/stream \\"
echo "    -H 'Content-Type: application/json' \\"
echo "    -d '{\"message\": \"List files in the mods folder\", \"user_id\": \"test\", \"project_id\": \"test\", \"conversation_id\": \"test\"}'"
echo ""
echo "=========================================="


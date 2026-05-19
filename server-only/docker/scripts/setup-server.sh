#!/bin/bash
# setup-server.sh - Universal Minecraft server setup script
# Handles: vanilla, fabric, forge, neoforge
#
# Environment variables:
#   MC_VERSION - Minecraft version (e.g., 1.21.11, 1.12.2)
#   MOD_LOADER - vanilla, fabric, forge, neoforge

set -e

echo "=========================================="
echo "Setting up Minecraft ${MC_VERSION} with ${MOD_LOADER}"
echo "=========================================="

cd /home/minecraft/server-template

case "${MOD_LOADER}" in
    "vanilla")
        echo "Installing Vanilla server..."
        # Download vanilla server from Mojang
        VERSION_MANIFEST=$(curl -s "https://launchermeta.mojang.com/mc/game/version_manifest.json")
        VERSION_URL=$(echo "$VERSION_MANIFEST" | jq -r ".versions[] | select(.id==\"${MC_VERSION}\") | .url")
        
        if [ -z "$VERSION_URL" ] || [ "$VERSION_URL" = "null" ]; then
            echo "ERROR: Version ${MC_VERSION} not found!"
            exit 1
        fi
        
        VERSION_DATA=$(curl -s "$VERSION_URL")
        SERVER_URL=$(echo "$VERSION_DATA" | jq -r '.downloads.server.url')
        
        echo "Downloading server.jar..."
        curl -L -o server.jar "$SERVER_URL"
        echo "Vanilla server installed!"
        ;;
        
    "fabric")
        echo "Installing Fabric server..."
        
        # Get latest Fabric loader version for this MC version
        FABRIC_VERSIONS=$(curl -s "https://meta.fabricmc.net/v2/versions/loader/${MC_VERSION}")
        FABRIC_LOADER=$(echo "$FABRIC_VERSIONS" | jq -r '.[0].loader.version // empty')
        
        if [ -z "$FABRIC_LOADER" ]; then
            echo "ERROR: No Fabric loader found for MC ${MC_VERSION}"
            echo "Fabric may not support this version. Try 'forge' instead."
            exit 1
        fi
        
        echo "Using Fabric Loader: $FABRIC_LOADER"
        
        # Download Fabric installer
        curl -L -o fabric-installer.jar "https://maven.fabricmc.net/net/fabricmc/fabric-installer/1.0.1/fabric-installer-1.0.1.jar"
        
        # Install Fabric server
        java -jar fabric-installer.jar server -mcversion "${MC_VERSION}" -loader "${FABRIC_LOADER}" -downloadMinecraft
        rm fabric-installer.jar
        
        # Try to download Fabric API if available
        echo "Checking for Fabric API..."
        FABRIC_API_VERSIONS=$(curl -s "https://api.modrinth.com/v2/project/P7dR8mSH/version?game_versions=%5B%22${MC_VERSION}%22%5D&loaders=%5B%22fabric%22%5D" 2>/dev/null || echo "[]")
        FABRIC_API_URL=$(echo "$FABRIC_API_VERSIONS" | jq -r '.[0].files[0].url // empty')
        
        if [ -n "$FABRIC_API_URL" ]; then
            FABRIC_API_NAME=$(echo "$FABRIC_API_VERSIONS" | jq -r '.[0].files[0].filename')
            echo "Downloading Fabric API: $FABRIC_API_NAME"
            curl -L -o "mods/${FABRIC_API_NAME}" "$FABRIC_API_URL"
        else
            echo "No Fabric API found for this version (optional)"
        fi
        
        echo "Fabric server installed!"
        ;;
        
    "forge")
        echo "Installing Forge server..."
        
        # Forge version mapping - get the recommended/latest forge for this MC version
        # Forge uses a different versioning scheme
        
        # Get Forge versions from their API
        FORGE_VERSIONS=$(curl -s "https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json")
        
        # Try to get recommended, fall back to latest
        FORGE_VERSION=$(echo "$FORGE_VERSIONS" | jq -r ".promos[\"${MC_VERSION}-recommended\"] // .promos[\"${MC_VERSION}-latest\"] // empty")
        
        if [ -z "$FORGE_VERSION" ]; then
            echo "ERROR: No Forge version found for MC ${MC_VERSION}"
            echo "Forge may not support this version."
            exit 1
        fi
        
        FULL_FORGE_VERSION="${MC_VERSION}-${FORGE_VERSION}"
        echo "Using Forge version: $FULL_FORGE_VERSION"
        
        # Download Forge installer
        FORGE_INSTALLER_URL="https://maven.minecraftforge.net/net/minecraftforge/forge/${FULL_FORGE_VERSION}/forge-${FULL_FORGE_VERSION}-installer.jar"
        echo "Downloading Forge installer from: $FORGE_INSTALLER_URL"
        curl -L -o forge-installer.jar "$FORGE_INSTALLER_URL"
        
        # Run Forge installer
        echo "Running Forge installer..."
        java -jar forge-installer.jar --installServer
        rm forge-installer.jar
        
        # Forge 1.17+ uses a different launch method
        if [ -f "run.sh" ]; then
            # Modern Forge (1.17+)
            chmod +x run.sh
            # Create a wrapper jar reference
            echo "Modern Forge detected"
        fi
        
        echo "Forge server installed!"
        ;;
        
    "neoforge")
        echo "Installing NeoForge server..."
        
        # NeoForge is for 1.20.1+ only
        # Get NeoForge versions
        NEOFORGE_VERSIONS=$(curl -s "https://maven.neoforged.net/api/maven/versions/releases/net/neoforged/neoforge")
        
        # Find version matching our MC version
        NEOFORGE_VERSION=$(echo "$NEOFORGE_VERSIONS" | jq -r ".versions[] | select(startswith(\"${MC_VERSION#1.}\")) | ." | tail -1)
        
        if [ -z "$NEOFORGE_VERSION" ]; then
            echo "ERROR: No NeoForge version found for MC ${MC_VERSION}"
            echo "NeoForge only supports MC 1.20.1+"
            exit 1
        fi
        
        echo "Using NeoForge version: $NEOFORGE_VERSION"
        
        # Download NeoForge installer
        NEOFORGE_URL="https://maven.neoforged.net/releases/net/neoforged/neoforge/${NEOFORGE_VERSION}/neoforge-${NEOFORGE_VERSION}-installer.jar"
        curl -L -o neoforge-installer.jar "$NEOFORGE_URL"
        
        # Run installer
        java -jar neoforge-installer.jar --installServer
        rm neoforge-installer.jar
        
        echo "NeoForge server installed!"
        ;;
        
    *)
        echo "ERROR: Unknown mod loader: ${MOD_LOADER}"
        echo "Supported loaders: vanilla, fabric, forge, neoforge"
        exit 1
        ;;
esac

echo ""
echo "Server setup complete!"
echo "Version: ${MC_VERSION}"
echo "Mod Loader: ${MOD_LOADER}"
ls -la




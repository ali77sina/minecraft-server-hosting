#!/bin/bash
# Minecraft Server Entrypoint for GKE
# Supports both warm mode (pre-download only) and normal mode (start immediately)

set -e

SERVER_DIR="/data"
WARM_MODE="${WARM_MODE:-false}"
GCS_BUCKET="${GCS_BUCKET:-gs://minecraft-ai-projects-1770543823}"

# Ensure directory exists and has correct permissions
mkdir -p "$SERVER_DIR"
chown -R minecraft:minecraft "$SERVER_DIR" 2>/dev/null || true
chmod 777 "$SERVER_DIR" 2>/dev/null || true

cd $SERVER_DIR

echo "=== Minecraft Server Container ==="
echo "Version: $MC_VERSION"
echo "Mod Loader: $MOD_LOADER"
echo "RAM: ${RAM_GB}GB"
echo "Warm Mode: $WARM_MODE"
echo "User ID: $USER_ID"
echo "Project ID: $PROJECT_ID"

# Function to load data from GCS
load_from_gcs() {
    if [ -z "$USER_ID" ] || [ -z "$PROJECT_ID" ]; then
        echo "[GCS] No USER_ID or PROJECT_ID set, skipping load"
        return 0
    fi
    
    GCS_PATH="${GCS_BUCKET}/${USER_ID}/${PROJECT_ID}/"
    echo "[GCS] Checking for existing data at $GCS_PATH"
    
    # List available versions
    VERSIONS=$(gsutil ls "$GCS_PATH" 2>/dev/null || echo "")
    
    if [ -z "$VERSIONS" ]; then
        echo "[GCS] No existing data found - starting fresh"
        return 0
    fi
    
    # Get the latest version (sorted by name, which includes timestamp)
    LATEST=$(echo "$VERSIONS" | sort -r | head -1)
    
    if [ -z "$LATEST" ]; then
        echo "[GCS] No versions found"
        return 0
    fi
    
    echo "[GCS] Loading data from $LATEST"
    
    # Download and extract
    gsutil cp "$LATEST" /tmp/restore.tar.gz
    
    if [ -f /tmp/restore.tar.gz ]; then
        # Extract, preserving existing files that aren't in the archive
        tar -xzf /tmp/restore.tar.gz -C /data
        rm /tmp/restore.tar.gz
        echo "[GCS] Data loaded successfully!"
        
        # Restore Claude session data if it was backed up
        if [ -d "/data/.claude_sessions" ]; then
            echo "[GCS] Restoring Claude session data"
            mkdir -p /home/minecraft/.claude
            cp -r /data/.claude_sessions/* /home/minecraft/.claude/ 2>/dev/null || true
            chown -R minecraft:minecraft /home/minecraft/.claude 2>/dev/null || true
        fi
        
        # Fix ownership after restore
        chown -R minecraft:minecraft /data 2>/dev/null || true
    else
        echo "[GCS] Failed to download archive"
    fi
}

# Function to save data to GCS
save_to_gcs() {
    if [ -z "$USER_ID" ] || [ -z "$PROJECT_ID" ]; then
        echo "[GCS] No USER_ID or PROJECT_ID set, skipping save"
        return 0
    fi
    
    TIMESTAMP=$(date +%s)
    ARCHIVE_NAME="v_${TIMESTAMP}.tar.gz"
    GCS_PATH="${GCS_BUCKET}/${USER_ID}/${PROJECT_ID}/${ARCHIVE_NAME}"
    
    echo "[GCS] Saving data to $GCS_PATH"
    
    # Also save Claude session data if it exists
    CLAUDE_DIR="/home/minecraft/.claude"
    if [ -d "$CLAUDE_DIR" ]; then
        echo "[GCS] Including Claude session data in backup"
        cp -r "$CLAUDE_DIR" /data/.claude_sessions 2>/dev/null || true
    fi
    
    cd /data
    tar -czf /tmp/${ARCHIVE_NAME} .
    gsutil cp /tmp/${ARCHIVE_NAME} "$GCS_PATH"
    rm /tmp/${ARCHIVE_NAME}
    
    echo "[GCS] Data saved successfully!"
}

# Load existing data from GCS (if any)
load_from_gcs

# Accept EULA
echo "eula=true" > eula.txt
chown minecraft:minecraft eula.txt 2>/dev/null || true

# Check if we need to reinstall (version or loader mismatch)
NEED_INSTALL=false
CURRENT_VERSION=""
CURRENT_LOADER=""

# Read current version from marker file if exists
if [ -f ".mc_version" ]; then
    CURRENT_VERSION=$(cat .mc_version)
fi
if [ -f ".mc_loader" ]; then
    CURRENT_LOADER=$(cat .mc_loader)
fi

# Check if version or loader changed
if [ "$CURRENT_VERSION" != "$MC_VERSION" ] || [ "$CURRENT_LOADER" != "$MOD_LOADER" ]; then
    echo "Version/loader change detected: $CURRENT_VERSION/$CURRENT_LOADER -> $MC_VERSION/$MOD_LOADER"
    NEED_INSTALL=true
    # Clean up old installation
    rm -f server.jar fabric-server-launch.jar fabric-server-launcher.properties 2>/dev/null || true
    rm -rf .fabric libraries versions 2>/dev/null || true
fi

# Install server if not exists or version changed
if [ ! -f "server.jar" ] && [ ! -f "fabric-server-launch.jar" ] || [ "$NEED_INSTALL" = "true" ]; then
    echo "Installing Minecraft server..."
    
    if [ "$MOD_LOADER" = "fabric" ]; then
        echo "Installing Fabric for MC $MC_VERSION..."
        java -jar /tmp/fabric-installer.jar server -mcversion $MC_VERSION -downloadMinecraft
    else
        echo "Downloading vanilla server for MC $MC_VERSION..."
        MANIFEST_URL="https://launchermeta.mojang.com/mc/game/version_manifest.json"
        VERSION_URL=$(curl -s $MANIFEST_URL | jq -r ".versions[] | select(.id==\"$MC_VERSION\") | .url")
        SERVER_URL=$(curl -s $VERSION_URL | jq -r '.downloads.server.url')
        wget -O server.jar "$SERVER_URL"
    fi
    
    # Save version markers
    echo "$MC_VERSION" > .mc_version
    echo "$MOD_LOADER" > .mc_loader
    
    echo "Minecraft server installed!"
fi

# Create default server.properties if not exists
if [ ! -f "server.properties" ]; then
    cat > server.properties << EOF
server-port=25565
max-players=20
motd=\u00a7b\u00a7lORCA \u00a7r\u00a77Minecraft Server
enable-command-block=true
spawn-protection=0
online-mode=false
EOF
fi

# Create CLAUDE.md for AI assistant context
cat > CLAUDE.md << CLAUDEMD
# Minecraft Server - AI Assistant Guide

## Server Configuration
- **Minecraft Version**: $MC_VERSION
- **Mod Loader**: $MOD_LOADER
- **RAM**: ${RAM_GB}GB
- **Server Directory**: /data/
- **Mods Directory**: /data/mods/
- **Datapacks**: /data/world/datapacks/

## Server Commands
\`\`\`bash
# Send command to Minecraft console
screen -S minecraft -X stuff "/command_here\n"

# OP all players
screen -S minecraft -X stuff "/op @a\n"

# Say welcome message
screen -S minecraft -X stuff "/say Hey there, welcome to ORCA!\n"

# Reload datapacks
screen -S minecraft -X stuff "/reload\n"
\`\`\`

## Installing Mods (Fabric)
\`\`\`bash
download-mod.sh lithium      # Game logic optimization
download-mod.sh ferritecore  # Memory optimization
\`\`\`

## Creating Datapacks
Directory structure:
\`\`\`
world/datapacks/my_pack/
├── pack.mcmeta
└── data/
    └── my_namespace/
        └── function/
            └── my_function.mcfunction
\`\`\`

## Server Configuration
Edit server.properties for:
- motd - Server message
- max-players - Player limit
- difficulty - peaceful/easy/normal/hard
- gamemode - survival/creative/adventure/spectator
CLAUDEMD

# Create start-minecraft script (can be called by API to start the server)
cat > /usr/local/bin/start-minecraft.sh << 'STARTSCRIPT'
#!/bin/bash
# Start Minecraft server with specified RAM
RAM_GB=${1:-4}
XMS=$((RAM_GB / 2))
XMX=$RAM_GB

cd /data

echo "Starting Minecraft server with ${XMS}G-${XMX}G heap..."

# Check if already running
if gosu minecraft screen -list 2>/dev/null | grep -q minecraft; then
    echo "Server already running"
    exit 0
fi

# Start server in screen session
gosu minecraft screen -dmS minecraft bash -c "
    if [ -f fabric-server-launch.jar ]; then
        java -Xms${XMS}G -Xmx${XMX}G -jar fabric-server-launch.jar nogui
    else
        java -Xms${XMS}G -Xmx${XMX}G -jar server.jar nogui
    fi
"

echo "Server starting..."
STARTSCRIPT
chmod +x /usr/local/bin/start-minecraft.sh

# Create restart script
cat > restart.sh << 'EOF'
#!/bin/bash
gosu minecraft screen -S minecraft -X stuff "/stop\n" 2>/dev/null || true
sleep 5
pkill -f "java.*jar" || true
sleep 2
RAM_GB=${RAM_GB:-4}
XMS=$((RAM_GB / 2))
XMX=$RAM_GB
cd /data
if [ -f "fabric-server-launch.jar" ]; then
    gosu minecraft screen -dmS minecraft java -Xms${XMS}G -Xmx${XMX}G -jar fabric-server-launch.jar nogui
else
    gosu minecraft screen -dmS minecraft java -Xms${XMS}G -Xmx${XMX}G -jar server.jar nogui
fi
echo "Server restarting..."
EOF
chmod +x restart.sh

# Create view-logs script
cat > view-logs.sh << 'EOF'
#!/bin/bash
LINES=${1:-50}
gosu minecraft screen -S minecraft -X hardcopy /tmp/mc-screen.log 2>/dev/null || echo "No screen session"
tail -n $LINES /tmp/mc-screen.log 2>/dev/null || echo "No logs yet"
EOF
chmod +x view-logs.sh

# Fix ownership
chown -R minecraft:minecraft /data 2>/dev/null || true

# If WARM_MODE is true, just keep container alive without starting Minecraft
if [ "$WARM_MODE" = "true" ]; then
    echo "=== Container ready (warm mode - Minecraft downloaded but not started) ==="
    echo "Use 'start-minecraft.sh <ram_gb>' to start the server"
    # Create a marker file to indicate warm status
    touch /tmp/warm_ready
    tail -f /dev/null
fi

# Normal mode - start Minecraft immediately
echo "=== Starting Minecraft server ==="
XMS=$((RAM_GB / 2))
XMX=$RAM_GB

cd /data
gosu minecraft screen -dmS minecraft bash -c "
    if [ -f fabric-server-launch.jar ]; then
        java -Xms${XMS}G -Xmx${XMX}G -jar fabric-server-launch.jar nogui
    else
        java -Xms${XMS}G -Xmx${XMX}G -jar server.jar nogui
    fi
"

# Wait for server to start, then send welcome message
sleep 60
gosu minecraft screen -S minecraft -X stuff '/say Hey there, welcome to ORCA!\n'

# Keep container running
tail -f /dev/null

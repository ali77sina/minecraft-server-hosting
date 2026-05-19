#!/bin/bash
# Minecraft Server Entrypoint for GKE - Pre-warming Mode
# Downloads and prepares Minecraft but doesn't start it
# The server is started later via API call

set -e

SERVER_DIR="/home/minecraft/server"
WARM_MODE="${WARM_MODE:-false}"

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

# Accept EULA
echo "eula=true" > eula.txt
chown minecraft:minecraft eula.txt 2>/dev/null || true

# Install server if not exists
if [ ! -f "server.jar" ] && [ ! -f "fabric-server-launch.jar" ]; then
    echo "Installing Minecraft server..."
    
    if [ "$MOD_LOADER" = "fabric" ]; then
        echo "Installing Fabric..."
        java -jar /tmp/fabric-installer.jar server -mcversion $MC_VERSION -downloadMinecraft
    else
        echo "Downloading vanilla server..."
        MANIFEST_URL="https://launchermeta.mojang.com/mc/game/version_manifest.json"
        VERSION_URL=$(curl -s $MANIFEST_URL | jq -r ".versions[] | select(.id==\"$MC_VERSION\") | .url")
        SERVER_URL=$(curl -s $VERSION_URL | jq -r '.downloads.server.url')
        wget -O server.jar "$SERVER_URL"
    fi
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
cat > CLAUDE.md << 'CLAUDEMD'
# Minecraft Server - AI Assistant Guide

## Server Configuration
- **Server Directory**: /home/minecraft/server/
- **Mods Directory**: /home/minecraft/server/mods/
- **Datapacks**: /home/minecraft/server/world/datapacks/

## Server Commands
```bash
# Send command to Minecraft console
screen -S minecraft -X stuff "/command_here\n"

# OP all players
screen -S minecraft -X stuff "/op @a\n"

# Say welcome message
screen -S minecraft -X stuff "/say Hey there, welcome to ORCA!\n"

# Reload datapacks
screen -S minecraft -X stuff "/reload\n"
```

## Installing Mods (Fabric)
```bash
download-mod.sh lithium      # Game logic optimization
download-mod.sh ferritecore  # Memory optimization
```

## Creating Datapacks
Directory structure:
```
world/datapacks/my_pack/
├── pack.mcmeta
└── data/
    └── my_namespace/
        └── function/
            └── my_function.mcfunction
```

## Server Configuration
Edit server.properties for:
- motd - Server message
- max-players - Player limit
- difficulty - peaceful/easy/normal/hard
- gamemode - survival/creative/adventure/spectator
CLAUDEMD

# Create start-minecraft script (called by API to start the server)
cat > /usr/local/bin/start-minecraft.sh << 'STARTSCRIPT'
#!/bin/bash
# Start Minecraft server with specified RAM
RAM_GB=${1:-4}
XMS=$((RAM_GB / 2))
XMX=$RAM_GB

cd /home/minecraft/server

# Update CLAUDE.md with actual RAM
sed -i "s/RAM_GB_PLACEHOLDER/${RAM_GB}GB/" CLAUDE.md 2>/dev/null || true

echo "Starting Minecraft server with ${XMS}G-${XMX}G heap..."

# Check if already running
if gosu minecraft screen -list | grep -q minecraft; then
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
screen -S minecraft -X stuff "/stop\n"
sleep 5
pkill -f "java.*jar" || true
sleep 2
RAM_GB=${RAM_GB:-4}
XMS=$((RAM_GB / 2))
XMX=$RAM_GB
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
chown -R minecraft:minecraft /home/minecraft 2>/dev/null || true

# If WARM_MODE is true, just keep container alive without starting Minecraft
if [ "$WARM_MODE" = "true" ]; then
    echo "=== Container ready (warm mode - Minecraft not started) ==="
    echo "Use start-minecraft.sh to start the server"
    # Create a marker file to indicate warm status
    touch /tmp/warm_ready
    tail -f /dev/null
fi

# Normal mode - start Minecraft immediately
echo "=== Starting Minecraft server ==="
XMS=$((RAM_GB / 2))
XMX=$RAM_GB

cd /home/minecraft/server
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

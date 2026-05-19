#!/bin/bash
set -e

echo "[Container] Starting Minecraft container..."
echo "[Container] GPU: $(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null || echo 'not detected')"
echo "[Container] DISPLAY: $DISPLAY"

# Minecraft version from env
MC_VERSION="${MC_VERSION:-1.21.11}"
MOD_LOADER="${MOD_LOADER:-fabric}"

echo "[Container] Minecraft version: $MC_VERSION, Mod loader: $MOD_LOADER"

# ============================================
# SET JAVA VERSION BASED ON MC VERSION
# ============================================
set_java_version() {
    local mc_version="$1"
    local java_version=""
    
    # Determine Java version from MC version
    case "$mc_version" in
        1.21.*|1.20.6|1.20.5)
            java_version="21"
            export JAVA_HOME="$JAVA_21_HOME"
            ;;
        1.20.*|1.19.*|1.18.*)
            java_version="17"
            export JAVA_HOME="$JAVA_17_HOME"
            ;;
        1.16.*|1.12.*|1.7.*)
            java_version="8"
            export JAVA_HOME="$JAVA_8_HOME"
            ;;
        *)
            java_version="21"
            export JAVA_HOME="$JAVA_21_HOME"
            ;;
    esac
    
    export PATH="$JAVA_HOME/bin:$PATH"
    echo "[Container] Set Java $java_version for MC $mc_version (JAVA_HOME=$JAVA_HOME)"
}

set_java_version "$MC_VERSION"

# ============================================
# COPY MOD TEMPLATE FOR THIS VERSION
# ============================================
setup_mod_template() {
    local mc_version="$1"
    local mod_loader="$2"
    local template_dir="/home/minecraft/templates/${mod_loader}-${mc_version}"
    local project_dir="/home/minecraft/project"
    
    # Check if template exists
    if [ -d "$template_dir" ]; then
        echo "[Container] Found template: $template_dir"
        
        # Create mod-template directory in project if not exists
        if [ ! -d "$project_dir/mod-template" ]; then
            echo "[Container] Copying mod template to project..."
            cp -r "$template_dir" "$project_dir/mod-template"
            echo "[Container] Mod template ready at $project_dir/mod-template"
        else
            echo "[Container] Mod template already exists in project"
        fi
    else
        echo "[Container] WARNING: No template found for $mod_loader-$mc_version"
        # List available templates
        echo "[Container] Available templates:"
        ls -la /home/minecraft/templates/ 2>/dev/null || echo "  (none)"
    fi
}

setup_mod_template "$MC_VERSION" "$MOD_LOADER"

# Ensure directories exist and have correct permissions
mkdir -p /home/minecraft/project/client/mods
mkdir -p /home/minecraft/project/server/mods
mkdir -p /home/minecraft/.minecraft/saves
mkdir -p /home/minecraft/.minecraft/mods

# ============================================
# GENERATE CLAUDE.MD WITH VERSION INFO
# ============================================
generate_claude_md() {
    local mc_version="$1"
    local mod_loader="$2"
    local version_config="/home/minecraft/version-config.json"
    
    # Get version-specific info from config
    local fabric_api=""
    local yarn_mappings=""
    local loom_version=""
    local forge_version=""
    local neoforge_version=""
    local java_version=""
    
    if [ -f "$version_config" ]; then
        case "$mod_loader" in
            fabric)
                fabric_api=$(jq -r ".fabric[\"$mc_version\"].fabric_api // \"\"" "$version_config")
                yarn_mappings=$(jq -r ".fabric[\"$mc_version\"].yarn_mappings // \"\"" "$version_config")
                loom_version=$(jq -r ".fabric[\"$mc_version\"].loom_version // \"\"" "$version_config")
                java_version=$(jq -r ".fabric[\"$mc_version\"].java_version // \"21\"" "$version_config")
                ;;
            forge)
                forge_version=$(jq -r ".forge[\"$mc_version\"].forge_version // \"\"" "$version_config")
                java_version=$(jq -r ".forge[\"$mc_version\"].java_version // \"21\"" "$version_config")
                ;;
            neoforge)
                neoforge_version=$(jq -r ".neoforge[\"$mc_version\"].neoforge_version // \"\"" "$version_config")
                java_version=$(jq -r ".neoforge[\"$mc_version\"].java_version // \"21\"" "$version_config")
                ;;
        esac
    fi

    cat > /home/minecraft/project/CLAUDE.md << CLAUDEEOF
# Minecraft AI Project - Claude Code Instructions

## Project Configuration
- **Minecraft Version: $mc_version**
- **Mod Loader: $mod_loader**
- **Java Version: $java_version**

## PRE-CONFIGURED MOD TEMPLATE

**A ready-to-use mod template is available at \`/home/minecraft/project/mod-template/\`**

To create a new mod:
\`\`\`bash
# 1. Copy template with your mod name
cp -r /home/minecraft/project/mod-template /home/minecraft/project/mymod

# 2. Rename package and mod ID in the files
cd /home/minecraft/project/mymod
# Edit gradle.properties to change mod_id, mod_name, etc.
# Edit src/main/resources/fabric.mod.json (or mods.toml for Forge)
# Rename/edit Java files

# 3. Build
./gradlew build

# 4. Copy JAR to mods folders
cp build/libs/*.jar /home/minecraft/.minecraft/mods/
cp build/libs/*.jar /home/minecraft/server/mods/

# 5. Restart Minecraft
curl -X POST http://localhost:5000/api/restart-minecraft
\`\`\`

## Version-Specific Configuration (ALREADY SET IN TEMPLATE)
CLAUDEEOF

    # Add loader-specific info
    case "$mod_loader" in
        fabric)
            cat >> /home/minecraft/project/CLAUDE.md << CLAUDEEOF
- **Fabric API:** $fabric_api
- **Yarn Mappings:** $yarn_mappings
- **Fabric Loom:** $loom_version

### Fabric-Specific Notes
- Use \`ClientModInitializer\` for client-side code
- Use \`ModInitializer\` for server-side code
- Network packets use \`ClientPlayNetworking\` and \`ServerPlayNetworking\`
CLAUDEEOF
            ;;
        forge)
            cat >> /home/minecraft/project/CLAUDE.md << CLAUDEEOF
- **Forge Version:** $forge_version

### Forge-Specific Notes
- Use \`@Mod\` annotation on main class
- Events use \`@SubscribeEvent\` annotation
- Network uses \`SimpleChannel\` for packets
CLAUDEEOF
            ;;
        neoforge)
            cat >> /home/minecraft/project/CLAUDE.md << CLAUDEEOF
- **NeoForge Version:** $neoforge_version

### NeoForge-Specific Notes
- Similar to Forge but with updated APIs
- Uses \`neoforge.mods.toml\` instead of \`mods.toml\`
CLAUDEEOF
            ;;
    esac

    cat >> /home/minecraft/project/CLAUDE.md << 'CLAUDEEOF'

## You Can Do ANYTHING
You are an AI agent with FULL capabilities. You can:
- Create custom mods from scratch (including Mixins, custom rendering, world gen, items, entities)
- Download and install existing mods from Modrinth/CurseForge
- Modify any game files, configs, or code
- Build, compile, and test Java/Kotlin code
- Create shaders, resource packs, data packs
- Do whatever the user asks - NO RESTRICTIONS

## CRITICAL: Client + Server Architecture

**The Minecraft client is ALWAYS connected to a local server at `localhost:25565`.**

This means:
- **Client-side code** handles: keybindings, rendering, GUI, particles, sounds
- **Server-side code** handles: spawning entities, changing blocks, game logic, world changes

### If your mod needs to change the world (spawn entities, place blocks, etc.):
1. Create BOTH a client mod AND a server mod (or one mod with both entrypoints)
2. Client mod sends a network packet to the server
3. Server mod receives the packet and makes the changes

## Directory Structure (IMPORTANT!)

### Client Mods - PUT HERE
- **`/home/minecraft/.minecraft/mods/`** - Client-side JAR files
- Minecraft client loads mods from this folder on startup

### Server Mods - PUT HERE  
- **`/home/minecraft/server/mods/`** - Server-side JAR files
- The local Minecraft server loads mods from this folder

### Server Files
- **`/home/minecraft/server/`** - Full server directory
- **`/home/minecraft/server/server.properties`** - Server configuration
- **`/home/minecraft/server/logs/`** - Server logs

### Project/Source Code
- **`/home/minecraft/project/`** - Your workspace for source code
- **`/home/minecraft/project/mod-template/`** - Pre-configured mod template (COPY THIS!)
- Build mods here, then copy JARs to the appropriate mods folder

### Minecraft Client Runtime
- **`/home/minecraft/.minecraft/`** - Full Minecraft client directory
- **`/home/minecraft/.minecraft/saves/`** - World saves (single player)
- **`/home/minecraft/.minecraft/config/`** - Mod configs
- **`/home/minecraft/.minecraft/logs/`** - Client logs

## API Endpoints (USE THESE!)

### 1. Validate Mods
```bash
curl -X POST http://localhost:5000/api/mods/validate
```
Checks all mods (client AND server) for validity.

### 2. Restart Game (Client + Server)
```bash
curl -X POST http://localhost:5000/api/restart-minecraft
```
Restarts BOTH the server and client with updated mods.

**Response on success:**
```json
{"success": true, "status": "running", "message": "Minecraft started successfully"}
```

**Response on crash:**
```json
{"success": false, "status": "crashed", "error": "...", "problematic_mod": "badmod.jar"}
```

### 3. Disable a Mod
```bash
curl -X POST http://localhost:5000/api/mods/disable -H "Content-Type: application/json" -d '{"mod_name": "badmod.jar", "side": "client"}'
```
Use `"side": "client"` or `"side": "server"` to specify which mods folder.

### 4. Get Logs
```bash
# Client logs
curl http://localhost:5000/api/logs/minecraft

# Server logs
curl http://localhost:5000/api/logs/server
```

## Mod Development Workflow

### FASTEST WAY (Use the template!):
```bash
# 1. Copy template
cp -r /home/minecraft/project/mod-template /home/minecraft/project/mymod

# 2. Edit gradle.properties - change mod_id, mod_name
# 3. Edit fabric.mod.json (or mods.toml) - change modId, name, entrypoints
# 4. Write your mod code in src/main/java/

# 5. Build (FAST - dependencies already cached!)
cd /home/minecraft/project/mymod && ./gradlew build

# 6. Deploy
cp build/libs/*.jar /home/minecraft/.minecraft/mods/
cp build/libs/*.jar /home/minecraft/server/mods/

# 7. Restart
curl -X POST http://localhost:5000/api/restart-minecraft
```

## Downloading Existing Mods
```bash
# Search for mod on Modrinth
curl -s "https://api.modrinth.com/v2/project/MOD_SLUG/version?game_versions=[\"$MC_VERSION\"]&loaders=[\"$MOD_LOADER\"]" | jq '.[0].files[0].url'

# Download to client mods
curl -L -o /home/minecraft/.minecraft/mods/modname.jar "DOWNLOAD_URL"

# Validate mod
ls -la /home/minecraft/.minecraft/mods/modname.jar  # Should be > 1KB
unzip -t /home/minecraft/.minecraft/mods/modname.jar  # Should show valid ZIP
```

## SECURITY NOTE
You are running inside an isolated container. You CANNOT:
- Access host system services
- Affect other users
- Crash the streaming server
- Access files outside /home/minecraft
CLAUDEEOF

    echo "[Container] Generated CLAUDE.md with version-specific info"
}

generate_claude_md "$MC_VERSION" "$MOD_LOADER"

# Symlink mods directories
ln -sf /home/minecraft/project/client/mods/* /home/minecraft/.minecraft/mods/ 2>/dev/null || true

# ============================================
# DOWNLOAD FABRIC API
# ============================================
download_fabric_api() {
    local TARGET_DIR="$1"
    
    if [ "$MOD_LOADER" != "fabric" ]; then
        echo "[Container] Not using Fabric, skipping Fabric API download"
        return
    fi
    
    FABRIC_API_PATH="$TARGET_DIR/fabric-api.jar"
    if [ -f "$FABRIC_API_PATH" ]; then
        echo "[Container] Fabric API already exists at $TARGET_DIR"
        return
    fi
    
    echo "[Container] Downloading Fabric API for MC $MC_VERSION to $TARGET_DIR..."
    
    MODRINTH_URL="https://api.modrinth.com/v2/project/P7dR8mSH/version?game_versions=%5B%22${MC_VERSION}%22%5D&loaders=%5B%22fabric%22%5D"
    
    DOWNLOAD_URL=$(curl -s "$MODRINTH_URL" | jq -r '.[0].files[0].url // empty')
    
    if [ -n "$DOWNLOAD_URL" ]; then
        if curl -L -o "$FABRIC_API_PATH" "$DOWNLOAD_URL" 2>/dev/null; then
            echo "[Container] Fabric API downloaded successfully to $TARGET_DIR"
        else
            echo "[Container] WARNING: Failed to download Fabric API"
        fi
    else
        echo "[Container] WARNING: Could not find Fabric API for MC $MC_VERSION"
    fi
}

# Download Fabric API to BOTH client and server
download_fabric_api "/home/minecraft/.minecraft/mods"
download_fabric_api "/home/minecraft/server/mods"

# ============================================
# START LOCAL MINECRAFT SERVER
# ============================================
echo "[Container] Starting local Minecraft server..."

mkdir -p /home/minecraft/server/mods
mkdir -p /home/minecraft/server/logs

cd /home/minecraft/server

# Create server.properties if not exists
if [ ! -f "server.properties" ]; then
    cat > server.properties << 'SERVERPROPS'
server-port=25565
online-mode=false
spawn-protection=0
gamemode=creative
difficulty=normal
max-players=2
motd=AI Minecraft Server
enable-command-block=true
allow-flight=true
level-name=world
SERVERPROPS
    echo "[Container] Created server.properties"
fi

# Create eula.txt
echo "eula=true" > eula.txt

# Download server JAR if not exists
SERVER_JAR="server.jar"
if [ ! -f "$SERVER_JAR" ]; then
    echo "[Container] Downloading Minecraft server..."
    
    if [ "$MOD_LOADER" = "fabric" ]; then
        # Get latest Fabric Loader version dynamically
        echo "[Container] Fetching latest Fabric Loader version..."
        FABRIC_LOADER_VERSION=$(curl -s "https://meta.fabricmc.net/v2/versions/loader" | python3 -c "
import sys, json
try:
    data = json.load(sys.stdin)
    for v in data:
        if v.get('stable', False):
            print(v['version'])
            break
    else:
        if data:
            print(data[0]['version'])
except:
    print('0.16.9')
" 2>/dev/null)
        
        echo "[Container] Using Fabric Loader version: $FABRIC_LOADER_VERSION"
        
        # Download Fabric server launcher
        FABRIC_INSTALLER_URL="https://meta.fabricmc.net/v2/versions/loader/${MC_VERSION}/${FABRIC_LOADER_VERSION}/1.0.1/server/jar"
        echo "[Container] Downloading Fabric server from: $FABRIC_INSTALLER_URL"
        curl -L -o "$SERVER_JAR" "$FABRIC_INSTALLER_URL" 2>/dev/null || {
            echo "[Container] WARNING: Failed to download Fabric server"
        }
    elif [ "$MOD_LOADER" = "forge" ]; then
        # Download vanilla server for Forge (Forge installer handles the rest)
        echo "[Container] Downloading vanilla server for Forge..."
        MANIFEST=$(curl -s "https://launchermeta.mojang.com/mc/game/version_manifest.json")
        VERSION_URL=$(echo "$MANIFEST" | python3 -c "
import sys, json
data = json.load(sys.stdin)
for v in data['versions']:
    if v['id'] == '$MC_VERSION':
        print(v['url'])
        break
" 2>/dev/null)
        if [ -n "$VERSION_URL" ]; then
            SERVER_URL=$(curl -s "$VERSION_URL" | python3 -c "
import sys, json
data = json.load(sys.stdin)
print(data.get('downloads', {}).get('server', {}).get('url', ''))
" 2>/dev/null)
            if [ -n "$SERVER_URL" ]; then
                curl -L -o "$SERVER_JAR" "$SERVER_URL" 2>/dev/null
            fi
        fi
    else
        # Download vanilla server
        echo "[Container] Downloading vanilla server..."
        MANIFEST=$(curl -s "https://launchermeta.mojang.com/mc/game/version_manifest.json")
        VERSION_URL=$(echo "$MANIFEST" | python3 -c "
import sys, json
data = json.load(sys.stdin)
for v in data['versions']:
    if v['id'] == '$MC_VERSION':
        print(v['url'])
        break
" 2>/dev/null)
        if [ -n "$VERSION_URL" ]; then
            SERVER_URL=$(curl -s "$VERSION_URL" | python3 -c "
import sys, json
data = json.load(sys.stdin)
print(data.get('downloads', {}).get('server', {}).get('url', ''))
" 2>/dev/null)
            if [ -n "$SERVER_URL" ]; then
                curl -L -o "$SERVER_JAR" "$SERVER_URL" 2>/dev/null
            fi
        fi
    fi
fi

# Start server in background
if [ -f "$SERVER_JAR" ]; then
    echo "[Container] Starting server with $SERVER_JAR..."
    java -Xmx2G -Xms1G -jar "$SERVER_JAR" nogui > /home/minecraft/server/logs/latest.log 2>&1 &
    SERVER_PID=$!
    echo "[Container] Server started with PID: $SERVER_PID"
    
    # Wait for server to be ready (check for "Done" in log)
    echo "[Container] Waiting for server to be ready..."
    TIMEOUT=120
    ELAPSED=0
    while [ $ELAPSED -lt $TIMEOUT ]; do
        if grep -q "Done" /home/minecraft/server/logs/latest.log 2>/dev/null; then
            echo "[Container] Server is ready!"
            break
        fi
        if ! kill -0 $SERVER_PID 2>/dev/null; then
            echo "[Container] WARNING: Server process died"
            cat /home/minecraft/server/logs/latest.log | tail -50
            break
        fi
        sleep 2
        ELAPSED=$((ELAPSED + 2))
        echo "[Container] Waiting... ($ELAPSED/$TIMEOUT)"
    done
    
    if [ $ELAPSED -ge $TIMEOUT ]; then
        echo "[Container] WARNING: Server startup timed out, continuing anyway..."
    fi
else
    echo "[Container] WARNING: No server JAR found, skipping server start"
fi

# ============================================
# START MINECRAFT CLIENT
# ============================================
echo "[Container] Starting Minecraft client on host display $DISPLAY..."

# Determine version string for portablemc
if [ "$MOD_LOADER" = "fabric" ]; then
    VERSION_STRING="fabric:$MC_VERSION"
elif [ "$MOD_LOADER" = "forge" ]; then
    VERSION_STRING="forge:$MC_VERSION"
elif [ "$MOD_LOADER" = "neoforge" ]; then
    VERSION_STRING="neoforge:$MC_VERSION"
else
    VERSION_STRING="$MC_VERSION"
fi

# Launch Minecraft - renders to HOST X11 display
if [ -n "$MC_USERNAME" ] && [ -n "$MC_UUID" ] && [ -n "$MC_TOKEN" ]; then
    echo "[Container] Launching with authenticated user: $MC_USERNAME"
    
    # Create auth session file for portablemc (required method)
    python3 << PYEOF
import json
import uuid

auth_data = {
    "client_id": str(uuid.uuid4()),
    "microsoft": {
        "sessions": {
            "$MC_USERNAME": {
                "access_token": "$MC_TOKEN",
                "username": "$MC_USERNAME",
                "uuid": "$MC_UUID".replace("-", ""),
                "client_id": str(uuid.uuid4()),
                "refresh_token": "",
                "app_id": "00000000402b5328",
                "redirect_uri": "https://login.live.com/oauth20_desktop.srf",
                "xuid": ""
            }
        }
    }
}

with open("/home/minecraft/.minecraft/portablemc_auth.json", "w") as f:
    json.dump(auth_data, f, indent=2)

print("[Container] Auth session file created")
PYEOF

    # Set fullscreen options
    cat > /home/minecraft/.minecraft/options.txt << 'OPTIONSEOF'
fullscreen:true
overrideWidth:1920
overrideHeight:1080
guiScale:3
renderDistance:12
fov:70.0
gamma:1.0
OPTIONSEOF

    # Add server to servers.dat so it shows in multiplayer
    python3 << 'PYEOF'
import struct

def write_nbt():
    data = bytearray()
    
    # TAG_Compound (root)
    data.append(0x0a)  # TAG_Compound
    data.extend(struct.pack('>H', 0))  # Empty name
    
    # TAG_List "servers"
    data.append(0x09)  # TAG_List
    name = b'servers'
    data.extend(struct.pack('>H', len(name)))
    data.extend(name)
    data.append(0x0a)  # List type: TAG_Compound
    data.extend(struct.pack('>I', 1))  # List length: 1 server
    
    # Server entry (TAG_Compound)
    # name
    data.append(0x08)  # TAG_String
    data.extend(struct.pack('>H', 4))
    data.extend(b'name')
    server_name = b'Local AI Server'
    data.extend(struct.pack('>H', len(server_name)))
    data.extend(server_name)
    
    # ip
    data.append(0x08)  # TAG_String
    data.extend(struct.pack('>H', 2))
    data.extend(b'ip')
    server_ip = b'localhost'
    data.extend(struct.pack('>H', len(server_ip)))
    data.extend(server_ip)
    
    # End of server compound
    data.append(0x00)
    
    # End of root compound
    data.append(0x00)
    
    return bytes(data)

nbt_data = write_nbt()
with open('/home/minecraft/.minecraft/servers.dat', 'wb') as f:
    f.write(nbt_data)

print("[Container] Created servers.dat with local server")
PYEOF

    # Launch with auth-service microsoft (reads from portablemc_auth.json)
    DISPLAY=:0 portablemc --work-dir /home/minecraft/.minecraft start "$VERSION_STRING" \
        --resolution 1920x1080 \
        -l "$MC_USERNAME" \
        --auth-service microsoft \
        --server localhost &
else
    echo "[Container] Launching in offline mode"
    
    # Set fullscreen options
    cat > /home/minecraft/.minecraft/options.txt << 'OPTIONSEOF'
fullscreen:true
overrideWidth:1920
overrideHeight:1080
guiScale:3
renderDistance:12
fov:70.0
gamma:1.0
OPTIONSEOF

    # Add server to servers.dat so it shows in multiplayer
    python3 << 'PYEOF'
import struct

def write_nbt():
    data = bytearray()
    data.append(0x0a)
    data.extend(struct.pack('>H', 0))
    data.append(0x09)
    name = b'servers'
    data.extend(struct.pack('>H', len(name)))
    data.extend(name)
    data.append(0x0a)
    data.extend(struct.pack('>I', 1))
    data.append(0x08)
    data.extend(struct.pack('>H', 4))
    data.extend(b'name')
    server_name = b'Local AI Server'
    data.extend(struct.pack('>H', len(server_name)))
    data.extend(server_name)
    data.append(0x08)
    data.extend(struct.pack('>H', 2))
    data.extend(b'ip')
    server_ip = b'localhost'
    data.extend(struct.pack('>H', len(server_ip)))
    data.extend(server_ip)
    data.append(0x00)
    data.append(0x00)
    return bytes(data)

nbt_data = write_nbt()
with open('/home/minecraft/.minecraft/servers.dat', 'wb') as f:
    f.write(nbt_data)
PYEOF

    DISPLAY=:0 portablemc --work-dir /home/minecraft/.minecraft start "$VERSION_STRING" \
        --resolution 1920x1080 \
        --username Player \
        --server localhost &
fi

# Keep container running
echo "[Container] Minecraft launched. Container ready."
tail -f /dev/null

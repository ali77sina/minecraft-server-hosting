"""
Minecraft Server-Only Service API

This Flask server manages Docker containers for Minecraft servers,
each with Claude Code integration for AI-assisted editing.

Endpoints:
- POST /api/server/create - Create a new server container
- POST /api/server/start - Start a stopped server
- POST /api/server/stop - Stop a running server
- DELETE /api/server/delete - Delete a server container
- GET /api/server/status - Get server status
- GET /api/server/logs - Get server logs
- POST /api/server/command - Send command to server console
- POST /api/chat/stream - Stream Claude Code responses (SSE)
- POST /api/project/save - Save project to GCS
- POST /api/project/load - Load project from GCS
- GET /api/health - Health check
"""

from flask import Flask, request, jsonify, Response
# from flask_cors import CORS  # Disabled - Caddy handles CORS to avoid duplicate headers
import docker
import subprocess
import os
import json
import uuid
import tempfile
import shutil
import threading
import time
from datetime import datetime

app = Flask(__name__)
# CORS(app, origins="*")  # Disabled - Caddy handles CORS to avoid duplicate headers

# Configuration
GCS_BUCKET = os.getenv("GCS_BUCKET", "gs://minecraft-ai-projects-1770543823")
ANTHROPIC_BASE_URL = os.getenv("ANTHROPIC_BASE_URL", "http://10.128.0.118:4000")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "sk-minecraft-ai-2026")

# Docker client
docker_client = docker.from_env()

# Container prefix for identification
CONTAINER_PREFIX = "mc-server-"

# Store session mappings (conversation_id -> claude_session_id)
session_map = {}

# Track last activity time for each container (for idle cleanup)
container_last_activity = {}
IDLE_TIMEOUT_HOURS = 2  # Stop containers idle for more than 2 hours

# Port allocation tracking
allocated_ports = set()
PORT_RANGE_START = 25565
PORT_RANGE_END = 25600

# Supported configurations
SUPPORTED_VERSIONS = {
    # Modern versions (Java 21)
    "1.21.11": {"java": 21, "loaders": ["vanilla", "fabric"]},
    "1.21.4": {"java": 21, "loaders": ["vanilla", "fabric", "neoforge"]},
    "1.21.1": {"java": 21, "loaders": ["vanilla", "fabric", "neoforge"]},
    "1.20.6": {"java": 21, "loaders": ["vanilla", "fabric", "forge", "neoforge"]},
    "1.20.4": {"java": 21, "loaders": ["vanilla", "fabric", "forge", "neoforge"]},
    "1.20.1": {"java": 17, "loaders": ["vanilla", "fabric", "forge", "neoforge"]},
    # 1.19.x (Java 17)
    "1.19.4": {"java": 17, "loaders": ["vanilla", "fabric", "forge"]},
    "1.19.2": {"java": 17, "loaders": ["vanilla", "fabric", "forge"]},
    # 1.18.x (Java 17)
    "1.18.2": {"java": 17, "loaders": ["vanilla", "fabric", "forge"]},
    # 1.16.x (Java 8-16)
    "1.16.5": {"java": 8, "loaders": ["vanilla", "fabric", "forge"]},
    # 1.12.x - Popular modded version (Java 8)
    "1.12.2": {"java": 8, "loaders": ["vanilla", "forge"]},
    # 1.7.10 - Classic modded version (Java 8)
    "1.7.10": {"java": 8, "loaders": ["vanilla", "forge"]},
}

SUPPORTED_LOADERS = ["vanilla", "fabric", "forge", "neoforge"]


def auto_save_project(user_id: str, project_id: str) -> dict:
    """Save a project to GCS automatically."""
    try:
        project_dir = get_project_dir(user_id, project_id)
        
        if not os.path.exists(project_dir):
            return {"success": False, "error": "Project not found"}
        
        # Create archive
        timestamp = int(time.time())
        archive_name = f"v_{timestamp}.tar.gz"
        archive_path = f"/tmp/{archive_name}"
        
        result = subprocess.run(
            ["tar", "--dereference", "-czf", archive_path, "-C", project_dir, "."],
            capture_output=True,
            timeout=60
        )
        
        if result.returncode != 0:
            return {"success": False, "error": "Failed to create archive"}
        
        # Upload to GCS
        gcs_path = f"{GCS_BUCKET}/{user_id}/{project_id}/{archive_name}"
        result = subprocess.run(
            ["gsutil", "cp", archive_path, gcs_path],
            capture_output=True,
            text=True,
            timeout=120
        )
        
        # Cleanup
        try:
            os.remove(archive_path)
        except:
            pass
        
        if result.returncode != 0:
            return {"success": False, "error": result.stderr}
        
        print(f"[AUTO-SAVE] Saved project {project_id} to {gcs_path}")
        return {"success": True, "version": f"v_{timestamp}"}
        
    except Exception as e:
        print(f"[AUTO-SAVE] Error: {e}")
        return {"success": False, "error": str(e)}


def cleanup_idle_containers():
    """
    Background task to stop and save idle containers.
    Called periodically by the cleanup thread.
    """
    try:
        current_time = time.time()
        idle_threshold = IDLE_TIMEOUT_HOURS * 3600  # Convert to seconds
        
        for container in docker_client.containers.list():
            if not container.name.startswith(CONTAINER_PREFIX):
                continue
            
            container_name = container.name
            
            # Get last activity time
            last_activity = container_last_activity.get(container_name, 0)
            
            # If no recorded activity, use container creation time
            if last_activity == 0:
                try:
                    created_str = container.attrs['Created']
                    # Parse ISO format: 2024-01-01T00:00:00.000000000Z
                    from datetime import datetime
                    created_dt = datetime.fromisoformat(created_str.replace('Z', '+00:00'))
                    last_activity = created_dt.timestamp()
                    container_last_activity[container_name] = last_activity
                except:
                    last_activity = current_time
            
            idle_time = current_time - last_activity
            
            if idle_time > idle_threshold:
                print(f"[CLEANUP] Container {container_name} idle for {idle_time/3600:.1f} hours, stopping...")
                
                # Get user_id and project_id from labels
                labels = container.labels
                user_id = labels.get("user_id")
                project_id = labels.get("project_id")
                
                # Auto-save before stopping
                if user_id and project_id:
                    print(f"[CLEANUP] Auto-saving project {project_id} before stop...")
                    auto_save_project(user_id, project_id)
                
                # Stop the container (don't remove it)
                try:
                    container.exec_run("screen -S minecraft -X stuff '/stop\\n'")
                    time.sleep(5)
                    container.stop(timeout=30)
                    print(f"[CLEANUP] Stopped container {container_name}")
                except Exception as e:
                    print(f"[CLEANUP] Error stopping {container_name}: {e}")
                
                # Remove from activity tracking
                if container_name in container_last_activity:
                    del container_last_activity[container_name]
                    
    except Exception as e:
        print(f"[CLEANUP] Error in cleanup task: {e}")


def update_container_activity(container_name: str):
    """Update the last activity time for a container."""
    container_last_activity[container_name] = time.time()


def start_cleanup_thread():
    """Start background thread for idle container cleanup."""
    def cleanup_loop():
        while True:
            time.sleep(300)  # Check every 5 minutes
            cleanup_idle_containers()
    
    cleanup_thread = threading.Thread(target=cleanup_loop, daemon=True)
    cleanup_thread.start()
    print("[CLEANUP] Started idle container cleanup thread")


# Start cleanup thread when module loads
start_cleanup_thread()


def get_image_name(mc_version: str, mod_loader: str) -> str:
    """Generate Docker image name for a specific version/loader combo."""
    return f"minecraft-server:{mc_version}-{mod_loader}"


def generate_claude_md(mc_version: str, mod_loader: str) -> str:
    """Generate dynamic CLAUDE.md content for a specific version and mod loader."""
    
    # Determine pack_format based on version
    pack_format_map = {
        "1.21.11": (94, True),  # (format, needs_min_max)
        "1.21.4": (61, False),
        "1.21.1": (48, False),
        "1.20.6": (41, False),
        "1.20.4": (26, False),
        "1.20.1": (15, False),
        "1.19.4": (12, False),
        "1.19.2": (10, False),
        "1.18.2": (9, False),
        "1.16.5": (6, False),
        "1.12.2": (3, False),
        "1.7.10": (1, False),
    }
    pack_format, needs_min_max = pack_format_map.get(mc_version, (15, False))
    
    # Loader-specific mod instructions
    if mod_loader == "fabric":
        mod_instructions = """### Installing Mods (Fabric)
```bash
# Performance mods
download-mod.sh lithium      # Game logic optimization
download-mod.sh ferritecore  # Memory optimization
download-mod.sh krypton      # Network optimization

# After installing, restart:
./restart.sh
```"""
    elif mod_loader == "forge":
        mod_instructions = """### Installing Mods (Forge)
```bash
# Performance mods
download-mod.sh cf:rubidium     # Forge version of Sodium
download-mod.sh cf:embeddium    # Another Sodium port

# Classic mods (1.12.2)
download-mod.sh cf:thaumcraft   # Magic mod
download-mod.sh cf:buildcraft   # Tech mod

# After installing, restart:
./restart.sh
```"""
    elif mod_loader == "neoforge":
        mod_instructions = """### Installing Mods (NeoForge)
```bash
# NeoForge mods from Modrinth
download-mod.sh embeddium    # Performance
download-mod.sh spark        # Profiler

# After installing, restart:
./restart.sh
```"""
    else:
        mod_instructions = """### Vanilla Server
No mods supported. Use datapacks for customization."""

    # Build pack.mcmeta example - handle min/max format separately
    if needs_min_max:
        pack_mcmeta = f'''```json
{{
  "pack": {{
    "pack_format": {pack_format},
    "min_format": {pack_format},
    "max_format": {pack_format},
    "description": "My Custom Datapack"
  }}
}}
```'''
    else:
        pack_mcmeta = f'''```json
{{
  "pack": {{
    "pack_format": {pack_format},
    "description": "My Custom Datapack"
  }}
}}
```'''

    return f"""# Minecraft Server - AI Assistant Guide

## 🎮 Server Configuration

| Property | Value |
|----------|-------|
| **Minecraft Version** | **{mc_version}** |
| **Mod Loader** | **{mod_loader}** |
| **Server Directory** | `/home/minecraft/server/` |
| **Mods Directory** | `/home/minecraft/server/mods/` |
| **Datapacks** | `/home/minecraft/server/world/datapacks/` |

## ⚠️ CRITICAL: Mod Validation

**After downloading ANY mod, ALWAYS validate it:**
```bash
# Validate all mods in the mods folder
curl -X POST http://172.17.0.1:5000/api/mods/validate \\
  -H "Content-Type: application/json" \\
  -d '{{"user_id": "USER_ID", "project_id": "PROJECT_ID"}}'
```

If validation returns `"status": "ERRORS_FOUND"`:
1. Delete the invalid mod files listed
2. Try downloading again with correct version
3. Re-validate until status is `"OK"`
4. Only then restart the server

## 🛠️ Server Commands

```bash
# Restart server (required after mod/config changes)
./restart.sh

# View server logs
./view-logs.sh
./view-logs.sh 100    # Last 100 lines

# Send command to Minecraft console
screen -S minecraft -X stuff "/command_here\\n"

# OP all players
screen -S minecraft -X stuff "/op @a\\n"
```

{mod_instructions}

## 📦 Mod Management

```bash
# Search for mods
search-mods.sh <query>

# Download and install
download-mod.sh <mod-slug>

# List installed mods
list-mods.sh
```

**IMPORTANT:** Only install mods compatible with **{mod_loader}** and **{mc_version}**!

## 📝 Creating Datapacks

### pack.mcmeta (for {mc_version})
{pack_mcmeta}

### Directory Structure
**⚠️ Use `function` (SINGULAR), NOT `functions`!**
```
world/datapacks/my_pack/
├── pack.mcmeta
└── data/
    └── my_namespace/
        └── function/              <-- SINGULAR!
            └── my_function.mcfunction
```

### After Creating Datapacks
```bash
screen -S minecraft -X stuff "/reload\\n"
sleep 2
screen -S minecraft -X stuff "/datapack list\\n"
screen -S minecraft -X stuff "/op @a\\n"
```

## 🔧 Server Configuration

Edit `/home/minecraft/server/server.properties`:
- `motd` - Server message
- `max-players` - Player limit
- `difficulty` - peaceful/easy/normal/hard
- `gamemode` - survival/creative/adventure/spectator
- `pvp` - true/false

**After editing, restart:** `./restart.sh`

## 🆘 Troubleshooting

### Mod not loading
1. Verify mod is for **{mod_loader}** (not a different loader)
2. Verify mod supports **{mc_version}**
3. Run mod validation to check for corrupted downloads
4. Check logs: `./view-logs.sh 50`

### Datapack not working
1. Check `function` folder name (singular!)
2. Verify pack_format is **{pack_format}**
3. Run: `screen -S minecraft -X stuff "/datapack list\\n"`
"""


def get_java_version(mc_version: str) -> int:
    """Get the required Java version for a Minecraft version."""
    if mc_version in SUPPORTED_VERSIONS:
        return SUPPORTED_VERSIONS[mc_version]["java"]
    # Default to Java 21 for unknown versions
    return 21


def build_server_image(mc_version: str, mod_loader: str) -> bool:
    """Build a Docker image for a specific MC version and mod loader."""
    image_name = get_image_name(mc_version, mod_loader)
    java_version = get_java_version(mc_version)
    
    print(f"[BUILD] Building image {image_name} (Java {java_version})...")
    
    try:
        # Build the image with build args
        # Use /build-context which is mounted from the host
        image, logs = docker_client.images.build(
            path="/build-context",  # Mounted from host directory
            dockerfile="Dockerfile.minecraft-server",
            tag=image_name,
            buildargs={
                "MC_VERSION": mc_version,
                "MOD_LOADER": mod_loader,
                "JAVA_VERSION": str(java_version),
            },
            rm=True,
        )
        print(f"[BUILD] Successfully built {image_name}")
        return True
    except Exception as e:
        print(f"[BUILD] Failed to build {image_name}: {e}")
        return False


def get_available_port():
    """Find an available port for a new Minecraft server."""
    # Get currently used ports from running containers
    for container in docker_client.containers.list(all=True):
        if container.name.startswith(CONTAINER_PREFIX):
            try:
                ports = container.attrs['NetworkSettings']['Ports']
                if ports and '25565/tcp' in ports and ports['25565/tcp']:
                    port = int(ports['25565/tcp'][0]['HostPort'])
                    allocated_ports.add(port)
            except (KeyError, TypeError, IndexError):
                pass
    
    # Find first available port
    for port in range(PORT_RANGE_START, PORT_RANGE_END):
        if port not in allocated_ports:
            allocated_ports.add(port)
            return port
    
    raise Exception("No available ports")


def get_container_name(user_id: str, project_id: str) -> str:
    """Generate container name from user and project IDs."""
    # Use short hashes for cleaner names
    return f"{CONTAINER_PREFIX}{project_id[:8]}"


# Host path for data directory - needed for Docker volume mounts
# Inside this container /data maps to HOST_DATA_DIR on the host
HOST_DATA_DIR = os.environ.get("HOST_DATA_DIR", "/home/alikavoosi/minecraft-server-service/data")


def get_project_dir(user_id: str, project_id: str) -> str:
    """Get the local project directory path (inside this container)."""
    return f"/data/projects/{user_id}/{project_id}"


def get_host_project_dir(user_id: str, project_id: str) -> str:
    """Get the host project directory path (for Docker volume mounts)."""
    return f"{HOST_DATA_DIR}/projects/{user_id}/{project_id}"


@app.route("/api/health", methods=["GET"])
def health():
    """Health check endpoint."""
    try:
        docker_client.ping()
        docker_ok = True
    except:
        docker_ok = False
    
    return jsonify({
        "status": "ok" if docker_ok else "degraded",
        "docker": docker_ok,
        "active_containers": len([c for c in docker_client.containers.list() 
                                  if c.name.startswith(CONTAINER_PREFIX)])
    })


@app.route("/api/versions", methods=["GET"])
def list_supported_versions():
    """
    List all supported Minecraft versions and mod loaders.
    
    Returns:
    {
        "versions": {
            "1.21.11": {"java": 21, "loaders": ["vanilla", "fabric"]},
            "1.12.2": {"java": 8, "loaders": ["vanilla", "forge"]},
            ...
        },
        "loaders": ["vanilla", "fabric", "forge", "neoforge"]
    }
    """
    return jsonify({
        "success": True,
        "versions": SUPPORTED_VERSIONS,
        "loaders": SUPPORTED_LOADERS,
        "default_version": "1.21.11",
        "default_loader": "fabric"
    })


@app.route("/api/server/download", methods=["POST", "OPTIONS"])
def download_server():
    """
    Download server files as a zip archive.
    
    Request body:
    {
        "user_id": "uuid",
        "project_id": "uuid"
    }
    
    Returns: ZIP file containing server files (datapacks, configs, etc.)
    """
    if request.method == "OPTIONS":
        response = app.make_default_options_response()
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Allow-Methods'] = 'POST, OPTIONS'
        response.headers['Access-Control-Allow-Headers'] = 'Content-Type'
        return response
    
    data = request.json
    user_id = data.get("user_id")
    project_id = data.get("project_id")
    
    if not user_id or not project_id:
        return jsonify({"success": False, "error": "Missing user_id or project_id"}), 400
    
    try:
        container_name = get_container_name(user_id, project_id)
        
        # Check if container exists
        try:
            container = docker_client.containers.get(container_name)
        except docker.errors.NotFound:
            return jsonify({"success": False, "error": "Server not found"}), 404
        
        # Create temp directory for zip
        with tempfile.TemporaryDirectory() as temp_dir:
            zip_name = f"minecraft-server-{project_id[:8]}"
            zip_path = os.path.join(temp_dir, f"{zip_name}.zip")
            
            # Copy files from container to temp directory
            export_dir = os.path.join(temp_dir, "export")
            os.makedirs(export_dir)
            
            # Use docker cp to copy server files
            # Copy key directories: datapacks, mods, config, server.properties
            files_to_copy = [
                ("world/datapacks", "datapacks"),
                ("mods", "mods"),
                ("config", "config"),
                ("server.properties", "server.properties"),
                ("ops.json", "ops.json"),
                ("whitelist.json", "whitelist.json"),
            ]
            
            for src, dst in files_to_copy:
                src_path = f"/home/minecraft/server/{src}"
                dst_path = os.path.join(export_dir, dst)
                
                # Check if file/dir exists in container
                check_result = container.exec_run(f"test -e {src_path}")
                if check_result.exit_code == 0:
                    # Use docker cp via subprocess (docker-py doesn't have easy cp)
                    try:
                        subprocess.run(
                            ["docker", "cp", f"{container_name}:{src_path}", dst_path],
                            check=True,
                            capture_output=True
                        )
                    except subprocess.CalledProcessError:
                        pass  # Skip if copy fails
            
            # Create zip file
            shutil.make_archive(
                os.path.join(temp_dir, zip_name),
                'zip',
                export_dir
            )
            
            # Read zip file and return
            with open(zip_path, 'rb') as f:
                zip_data = f.read()
            
            return Response(
                zip_data,
                mimetype='application/zip',
                headers={
                    'Content-Disposition': f'attachment; filename={zip_name}.zip',
                    'Content-Length': str(len(zip_data)),
                    'Access-Control-Allow-Origin': '*'
                }
            )
    
    except Exception as e:
        print(f"[API] Error in download_server: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/server/create", methods=["POST", "OPTIONS"])
def create_server():
    """
    Create a new Minecraft server container.
    
    Request body:
    {
        "user_id": "uuid",
        "project_id": "uuid",
        "server_name": "optional display name",
        "mc_version": "1.21.11",  // Optional, defaults to 1.21.11
        "mod_loader": "fabric"    // Optional: vanilla, fabric, forge, neoforge
    }
    """
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        server_name = data.get("server_name", "Minecraft Server")
        mc_version = data.get("mc_version", "1.21.11")
        mod_loader = data.get("mod_loader", "fabric")
        
        if not user_id or not project_id:
            return jsonify({"success": False, "error": "user_id and project_id required"}), 400
        
        # Validate version and loader
        if mc_version not in SUPPORTED_VERSIONS:
            return jsonify({
                "success": False, 
                "error": f"Unsupported MC version: {mc_version}",
                "supported_versions": list(SUPPORTED_VERSIONS.keys())
            }), 400
        
        if mod_loader not in SUPPORTED_LOADERS:
            return jsonify({
                "success": False,
                "error": f"Unsupported mod loader: {mod_loader}",
                "supported_loaders": SUPPORTED_LOADERS
            }), 400
        
        # Check if loader is supported for this version
        supported_loaders_for_version = SUPPORTED_VERSIONS[mc_version]["loaders"]
        if mod_loader not in supported_loaders_for_version:
            return jsonify({
                "success": False,
                "error": f"{mod_loader} is not available for MC {mc_version}",
                "available_loaders": supported_loaders_for_version
            }), 400
        
        container_name = get_container_name(user_id, project_id)
        
        # Check if container already exists
        try:
            existing = docker_client.containers.get(container_name)
            return jsonify({
                "success": True,
                "message": "Server already exists",
                "container_id": existing.id,
                "status": existing.status
            })
        except docker.errors.NotFound:
            pass
        
        # Create project directory
        project_dir = get_project_dir(user_id, project_id)
        os.makedirs(project_dir, exist_ok=True)
        
        # Set permissions so minecraft user (uid 1000) can write to the directory
        try:
            os.chmod(project_dir, 0o777)
        except Exception as e:
            print(f"Failed to chmod: {e}")
        
        # Get available port
        port = get_available_port()
        
        # Get image name for this version/loader combo
        image_name = get_image_name(mc_version, mod_loader)
        
        # Check if image exists, build if not
        try:
            docker_client.images.get(image_name)
        except docker.errors.ImageNotFound:
            # Try to build the image
            print(f"[CREATE] Image {image_name} not found, building...")
            if not build_server_image(mc_version, mod_loader):
                return jsonify({
                    "success": False, 
                    "error": f"Failed to build server image for MC {mc_version} with {mod_loader}"
                }), 500
        
        # Create and start container
        host_project_dir = get_host_project_dir(user_id, project_id)
        container = docker_client.containers.run(
            image_name,
            name=container_name,
            detach=True,
            ports={"25565/tcp": port},
            volumes={
                host_project_dir: {"bind": "/home/minecraft/server", "mode": "rw"}
            },
            environment={
                "SERVER_NAME": server_name,
                "MC_VERSION": mc_version,
                "MOD_LOADER": mod_loader,
                "ANTHROPIC_BASE_URL": ANTHROPIC_BASE_URL,
                "ANTHROPIC_API_KEY": ANTHROPIC_API_KEY,
            },
            labels={
                "user_id": user_id,
                "project_id": project_id,
                "server_name": server_name,
                "mc_version": mc_version,
                "mod_loader": mod_loader,
            },
            mem_limit="4g",
            cpu_period=100000,
            cpu_quota=200000,  # 2 CPUs max
        )
        
        # Generate dynamic CLAUDE.md for this specific version/loader
        try:
            claude_md_content = generate_claude_md(mc_version, mod_loader)
            claude_md_path = os.path.join(project_dir, "CLAUDE.md")
            with open(claude_md_path, 'w') as f:
                f.write(claude_md_content)
            print(f"[CREATE] Generated CLAUDE.md for {mc_version} {mod_loader}")
        except Exception as e:
            print(f"[CREATE] Warning: Failed to generate CLAUDE.md: {e}")
        
        return jsonify({
            "success": True,
            "container_id": container.id,
            "container_name": container_name,
            "port": port,
            "mc_version": mc_version,
            "mod_loader": mod_loader,
            "status": "starting"
        })
        
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/server/start", methods=["POST", "OPTIONS"])
def start_server():
    """Start a stopped server container."""
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        
        container_name = get_container_name(user_id, project_id)
        container = docker_client.containers.get(container_name)
        
        if container.status != "running":
            container.start()
        
        return jsonify({
            "success": True,
            "status": "running"
        })
        
    except docker.errors.NotFound:
        return jsonify({"success": False, "error": "Server not found"}), 404
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/server/stop", methods=["POST", "OPTIONS"])
def stop_server():
    """Stop a running server container."""
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        
        container_name = get_container_name(user_id, project_id)
        container = docker_client.containers.get(container_name)
        
        if container.status == "running":
            # Send stop command to Minecraft first
            container.exec_run("screen -S minecraft -X stuff '/stop\\n'")
            time.sleep(5)
            container.stop(timeout=30)
        
        return jsonify({
            "success": True,
            "status": "stopped"
        })
        
    except docker.errors.NotFound:
        return jsonify({"success": False, "error": "Server not found"}), 404
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/server/delete", methods=["DELETE", "OPTIONS"])
def delete_server():
    """Delete a server container and optionally its data."""
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        delete_data = data.get("delete_data", False)
        
        container_name = get_container_name(user_id, project_id)
        
        try:
            container = docker_client.containers.get(container_name)
            container.remove(force=True)
        except docker.errors.NotFound:
            pass
        
        if delete_data:
            project_dir = get_project_dir(user_id, project_id)
            if os.path.exists(project_dir):
                shutil.rmtree(project_dir)
        
        return jsonify({"success": True})
        
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/server/status", methods=["POST", "OPTIONS"])
def server_status():
    """Get status of a server container with real metadata."""
    if request.method == "OPTIONS":
        return "", 200

    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")

        container_name = get_container_name(user_id, project_id)
        container = docker_client.containers.get(container_name)

        # Update activity tracking (status polling counts as activity)
        if container.status == "running":
            update_container_activity(container_name)

        # Get port mapping
        port = None
        try:
            ports = container.attrs['NetworkSettings']['Ports']
            if ports and '25565/tcp' in ports and ports['25565/tcp']:
                port = int(ports['25565/tcp'][0]['HostPort'])
        except (KeyError, TypeError, IndexError):
            pass

        # Get version and mod loader from container labels (fallback)
        labels = container.labels
        server_version = labels.get("mc_version", "unknown")
        mod_loader = labels.get("mod_loader", "vanilla")
        max_players = 20
        is_minecraft_running = False
        
        if container.status == "running":
            # Check if Minecraft process is running (either vanilla, Fabric, or Forge)
            try:
                result = container.exec_run("pgrep -f 'java.*jar'", demux=True)
                is_minecraft_running = result.exit_code == 0
            except:
                pass
            
            # Get max players from server.properties
            try:
                result = container.exec_run("grep '^max-players=' /home/minecraft/server/server.properties", demux=True)
                if result.exit_code == 0 and result.output[0]:
                    line = result.output[0].decode().strip()
                    max_players = int(line.split('=')[1])
            except:
                pass
            
            # Get actual server version from server logs (most reliable)
            try:
                logs = container.logs(tail=100).decode('utf-8')
                # Look for version patterns in logs
                # Fabric: "Loading Minecraft 1.21.1"
                # Vanilla: "Starting minecraft server version 1.21.1"
                import re
                version_patterns = [
                    r'Loading Minecraft (\d+\.\d+\.?\d*)',
                    r'Starting minecraft server version (\d+\.\d+\.?\d*)',
                    r'minecraft server version (\d+\.\d+\.?\d*)',
                    r'Version:\s*(\d+\.\d+\.?\d*)',
                ]
                for pattern in version_patterns:
                    match = re.search(pattern, logs, re.IGNORECASE)
                    if match:
                        server_version = match.group(1)
                        break
            except:
                pass
        
        return jsonify({
            "success": True,
            "status": container.status,
            "minecraft_running": is_minecraft_running,
            "container_id": container.id,
            "port": port,
            "server_version": server_version,
            "mod_loader": mod_loader,
            "max_players": max_players,
            "created": container.attrs['Created']
        })
        
    except docker.errors.NotFound:
        return jsonify({"success": False, "error": "Server not found", "status": "not_found"}), 404
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/server/logs", methods=["POST", "OPTIONS"])
def server_logs():
    """Get logs from a server container."""
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        tail = data.get("tail", 100)
        
        container_name = get_container_name(user_id, project_id)
        container = docker_client.containers.get(container_name)
        
        logs = container.logs(tail=tail, timestamps=True).decode('utf-8')
        
        return jsonify({
            "success": True,
            "logs": logs
        })
        
    except docker.errors.NotFound:
        return jsonify({"success": False, "error": "Server not found"}), 404
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/server/command", methods=["POST", "OPTIONS"])
def server_command():
    """Send a command to the Minecraft server console."""
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        command = data.get("command")
        
        if not command:
            return jsonify({"success": False, "error": "command required"}), 400
        
        container_name = get_container_name(user_id, project_id)
        container = docker_client.containers.get(container_name)
        
        # Send command to screen session
        escaped_cmd = command.replace("'", "'\"'\"'")
        result = container.exec_run(f"screen -S minecraft -X stuff '{escaped_cmd}\\n'")
        
        return jsonify({
            "success": True,
            "exit_code": result.exit_code
        })
        
    except docker.errors.NotFound:
        return jsonify({"success": False, "error": "Server not found"}), 404
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/chat/stream", methods=["POST", "OPTIONS"])
def chat_stream():
    """
    Stream Claude Code responses using SSE.
    
    Request body:
    {
        "user_id": "uuid",
        "project_id": "uuid",
        "message": "user message",
        "conversation_id": "optional uuid for resume",
        "mc_version": "1.21.11",  // Optional, defaults to 1.21.11
        "mod_loader": "fabric"    // Optional, defaults to fabric
    }
    """
    if request.method == "OPTIONS":
        return "", 200
    
    data = request.get_json()
    user_id = data.get("user_id")
    project_id = data.get("project_id")
    message = data.get("message")
    conversation_id = data.get("conversation_id")
    model = data.get("model", "claude-sonnet-4-5")
    mc_version = data.get("mc_version", "1.21.11")
    mod_loader = data.get("mod_loader", "fabric")
    
    if not message:
        return jsonify({"success": False, "error": "message required"}), 400
    
    if not user_id or not project_id:
        return jsonify({"success": False, "error": "user_id and project_id required"}), 400
    
    def generate():
        nonlocal conversation_id
        
        try:
            # Get container name for this project
            container_name = get_container_name(user_id, project_id)
            print(f"[CHAT] Looking for container: {container_name}")
            
            # Update activity tracking
            update_container_activity(container_name)
            
            # Auto-create container if it doesn't exist
            try:
                container = docker_client.containers.get(container_name)
                print(f"[CHAT] Found container, status: {container.status}")
                if container.status != "running":
                    yield f"data: {json.dumps({'type': 'system', 'content': 'Starting server...'})}\n\n"
                    container.start()
                    # Wait for server to start
                    time.sleep(10)
            except docker.errors.NotFound:
                # Container doesn't exist - create it automatically
                print(f"[CHAT] Container not found, creating with {mc_version} {mod_loader}...")
                yield f"data: {json.dumps({'type': 'system', 'content': f'Creating {mc_version} {mod_loader} server for first time...'})}\n\n"
                
                # Create project directory
                project_dir = get_project_dir(user_id, project_id)
                os.makedirs(project_dir, exist_ok=True)
                try:
                    os.chmod(project_dir, 0o777)
                except:
                    pass
                
                # Get available port
                port = get_available_port()
                
                # Validate version and loader
                if mc_version not in SUPPORTED_VERSIONS:
                    yield f"data: {json.dumps({'type': 'error', 'content': f'Unsupported Minecraft version: {mc_version}'})}\n\n"
                    return
                
                if mod_loader not in SUPPORTED_VERSIONS[mc_version]["loaders"]:
                    yield f"data: {json.dumps({'type': 'error', 'content': f'{mod_loader} is not available for MC {mc_version}'})}\n\n"
                    return
                
                # Get image name for this version/loader
                image_name = get_image_name(mc_version, mod_loader)
                
                # Check if image exists, if not build it
                try:
                    docker_client.images.get(image_name)
                    print(f"[CHAT] Found existing image: {image_name}")
                except docker.errors.ImageNotFound:
                    print(f"[CHAT] Image {image_name} not found, building...")
                    yield f"data: {json.dumps({'type': 'system', 'content': f'Building {mc_version} {mod_loader} image (this may take a few minutes)...'})}\n\n"
                    if not build_server_image(mc_version, mod_loader):
                        yield f"data: {json.dumps({'type': 'error', 'content': f'Failed to build image for {mc_version} {mod_loader}'})}\n\n"
                        return
                
                # Create container
                host_project_dir = get_host_project_dir(user_id, project_id)
                container = docker_client.containers.run(
                    image_name,
                    name=container_name,
                    detach=True,
                    ports={"25565/tcp": port},
                    volumes={
                        host_project_dir: {"bind": "/home/minecraft/server", "mode": "rw"}
                    },
                    environment={
                        "ANTHROPIC_BASE_URL": ANTHROPIC_BASE_URL,
                        "ANTHROPIC_API_KEY": ANTHROPIC_API_KEY,
                        "MC_VERSION": mc_version,
                        "MOD_LOADER": mod_loader,
                    },
                    labels={
                        "user_id": user_id,
                        "project_id": project_id,
                        "mc_version": mc_version,
                        "mod_loader": mod_loader,
                    },
                    mem_limit="4g",
                    cpu_period=100000,
                    cpu_quota=200000,
                )
                
                # Generate dynamic CLAUDE.md for this specific version/loader
                try:
                    claude_md_content = generate_claude_md(mc_version, mod_loader)
                    local_project_dir = get_project_dir(user_id, project_id)
                    claude_md_path = os.path.join(local_project_dir, "CLAUDE.md")
                    with open(claude_md_path, 'w') as f:
                        f.write(claude_md_content)
                    print(f"[CHAT] Generated CLAUDE.md for {mc_version} {mod_loader}")
                except Exception as e:
                    print(f"[CHAT] Warning: Failed to generate CLAUDE.md: {e}")
                
                print(f"[CHAT] Container created: {container.id}")
                yield f"data: {json.dumps({'type': 'system', 'content': f'Server created on port {port}. Starting up...'})}\n\n"
                # Wait for server to initialize
                time.sleep(15)
            
            # Build Claude Code command to run INSIDE the Minecraft container
            # Claude Code runs in the same container as the server - full control!
            claude_cmd = [
                "claude", "-p", message,
                "--output-format", "stream-json",
                "--verbose",
                "--dangerously-skip-permissions",
                "--model", model
            ]
            
            # Handle conversation resume
            if conversation_id and conversation_id in session_map:
                claude_cmd.extend(["--resume", session_map[conversation_id]])
            else:
                if not conversation_id:
                    conversation_id = str(uuid.uuid4())
            
            # Run claude inside the container using docker exec
            # Working directory is /home/minecraft/server where all server files are
            exec_cmd = [
                "docker", "exec",
                "-e", f"ANTHROPIC_BASE_URL={ANTHROPIC_BASE_URL}",
                "-e", f"ANTHROPIC_API_KEY={ANTHROPIC_API_KEY}",
                "-w", "/home/minecraft/server",
                container_name
            ] + claude_cmd
            
            # Start Claude Code process inside the Minecraft container
            process = subprocess.Popen(
                exec_cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1
            )
            
            # Send init event
            yield f"data: {json.dumps({'type': 'init', 'conversation_id': conversation_id})}\n\n"
            
            # Stream output
            for line in iter(process.stdout.readline, ''):
                if line.strip():
                    try:
                        data = json.loads(line.strip())
                        event_type = data.get("type")
                        
                        if event_type == "system":
                            session_id = data.get("session_id")
                            if session_id:
                                session_map[conversation_id] = session_id
                            event = {
                                "type": "system",
                                "subtype": data.get("subtype"),
                                "tools": data.get("tools", [])
                            }
                            yield f"data: {json.dumps(event)}\n\n"
                            
                        elif event_type == "assistant":
                            msg = data.get("message", {})
                            content = msg.get("content", [])
                            for item in content:
                                if item.get("type") == "text":
                                    event = {"type": "text", "content": item.get("text", "")}
                                    yield f"data: {json.dumps(event)}\n\n"
                                elif item.get("type") == "tool_use":
                                    event = {"type": "tool", "name": item.get("name"), "input": item.get("input")}
                                    yield f"data: {json.dumps(event)}\n\n"
                                    
                        elif event_type == "user":
                            tool_result = data.get("tool_use_result", {})
                            if tool_result:
                                event = {"type": "tool_result", "content": str(tool_result)[:500]}
                                yield f"data: {json.dumps(event)}\n\n"
                                
                        elif event_type == "result":
                            session_id = data.get("session_id")
                            if session_id and conversation_id:
                                session_map[conversation_id] = session_id
                            event = {
                                "type": "done",
                                "result": data.get("result", ""),
                                "cost": data.get("total_cost_usd", 0),
                                "conversation_id": conversation_id,
                                "session_id": session_id
                            }
                            yield f"data: {json.dumps(event)}\n\n"
                            
                    except json.JSONDecodeError:
                        pass
            
            process.wait()
            
        except Exception as e:
            yield f"data: {json.dumps({'type': 'error', 'content': str(e)})}\n\n"
    
    return Response(generate(), mimetype='text/event-stream', headers={
        'Cache-Control': 'no-cache',
        'X-Accel-Buffering': 'no'
    })


@app.route("/api/project/save", methods=["POST", "OPTIONS"])
def save_project():
    """Save project to GCS."""
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        label = data.get("label", "")
        
        if not user_id or not project_id:
            return jsonify({"success": False, "error": "user_id and project_id required"}), 400
        
        project_dir = get_project_dir(user_id, project_id)
        
        if not os.path.exists(project_dir):
            return jsonify({"success": False, "error": "Project not found"}), 404
        
        # Create archive
        timestamp = int(time.time())
        archive_name = f"v_{timestamp}.tar.gz"
        archive_path = f"/tmp/{archive_name}"
        
        subprocess.run(
            ["tar", "--dereference", "-czf", archive_path, "-C", project_dir, "."],
            capture_output=True,
            check=True
        )
        
        # Upload to GCS
        gcs_path = f"{GCS_BUCKET}/{user_id}/{project_id}/{archive_name}"
        result = subprocess.run(
            ["gsutil", "cp", archive_path, gcs_path],
            capture_output=True,
            text=True,
            timeout=120
        )
        
        # Cleanup
        os.remove(archive_path)
        
        if result.returncode != 0:
            return jsonify({"success": False, "error": result.stderr}), 500
        
        return jsonify({
            "success": True,
            "version": f"v_{timestamp}",
            "gcs_path": gcs_path
        })
        
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/project/load", methods=["POST", "OPTIONS"])
def load_project():
    """Load project from GCS."""
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        version = data.get("version", "latest")
        
        if not user_id or not project_id:
            return jsonify({"success": False, "error": "user_id and project_id required"}), 400
        
        project_dir = get_project_dir(user_id, project_id)
        gcs_base = f"{GCS_BUCKET}/{user_id}/{project_id}"
        
        # Determine which file to download
        if version == "latest":
            result = subprocess.run(
                ["gsutil", "ls", f"{gcs_base}/v_*.tar.gz"],
                capture_output=True,
                text=True,
                timeout=30
            )
            if result.returncode != 0 or not result.stdout.strip():
                # No existing project, create empty
                os.makedirs(project_dir, exist_ok=True)
                return jsonify({"success": True, "message": "New project created"})
            
            versions = sorted(result.stdout.strip().split('\n'))
            gcs_file = versions[-1]
        else:
            gcs_file = f"{gcs_base}/{version}.tar.gz"
        
        # Download archive
        archive_path = f"/tmp/project_{project_id}.tar.gz"
        result = subprocess.run(
            ["gsutil", "cp", gcs_file, archive_path],
            capture_output=True,
            text=True,
            timeout=120
        )
        
        if result.returncode != 0:
            return jsonify({"success": False, "error": result.stderr}), 500
        
        # Clear and extract
        if os.path.exists(project_dir):
            shutil.rmtree(project_dir)
        os.makedirs(project_dir)
        
        subprocess.run(
            ["tar", "-xzf", archive_path, "-C", project_dir],
            capture_output=True,
            check=True
        )
        
        # Cleanup
        os.remove(archive_path)
        
        return jsonify({
            "success": True,
            "loaded_from": gcs_file
        })
        
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/project/versions", methods=["POST", "OPTIONS"])
def list_versions():
    """List saved versions for a project."""
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        
        if not user_id or not project_id:
            return jsonify({"success": False, "error": "user_id and project_id required"}), 400
        
        gcs_path = f"{GCS_BUCKET}/{user_id}/{project_id}/"
        result = subprocess.run(
            ["gsutil", "ls", "-l", f"{gcs_path}v_*.tar.gz"],
            capture_output=True,
            text=True,
            timeout=30
        )
        
        versions = []
        if result.returncode == 0:
            for line in result.stdout.strip().split('\n'):
                if line.strip() and 'v_' in line:
                    parts = line.strip().split()
                    if len(parts) >= 3:
                        gcs_url = parts[-1]
                        filename = gcs_url.split('/')[-1]
                        if filename.startswith('v_') and filename.endswith('.tar.gz'):
                            timestamp_str = filename[2:-7]
                            try:
                                timestamp = int(timestamp_str)
                                versions.append({
                                    "version_id": filename.replace('.tar.gz', ''),
                                    "timestamp": timestamp
                                })
                            except ValueError:
                                pass
        
        versions.sort(key=lambda x: x['timestamp'], reverse=True)
        
        return jsonify({"success": True, "versions": versions})
        
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/servers/list", methods=["POST", "OPTIONS"])
def list_servers():
    """List all servers for a user."""
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        
        if not user_id:
            return jsonify({"success": False, "error": "user_id required"}), 400
        
        servers = []
        for container in docker_client.containers.list(all=True):
            if container.name.startswith(CONTAINER_PREFIX):
                labels = container.labels
                if labels.get("user_id") == user_id:
                    # Get port
                    port = None
                    try:
                        ports = container.attrs['NetworkSettings']['Ports']
                        if ports and '25565/tcp' in ports and ports['25565/tcp']:
                            port = int(ports['25565/tcp'][0]['HostPort'])
                    except (KeyError, TypeError, IndexError):
                        pass
                    
                    servers.append({
                        "container_id": container.id,
                        "container_name": container.name,
                        "project_id": labels.get("project_id"),
                        "server_name": labels.get("server_name", "Minecraft Server"),
                        "status": container.status,
                        "port": port,
                        "created": container.attrs['Created']
                    })
        
        return jsonify({"success": True, "servers": servers})
        
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/mods/search", methods=["POST", "OPTIONS"])
def search_mods():
    """
    Search for mods on Modrinth.
    
    Request body:
    {
        "query": "search term",
        "limit": 10
    }
    """
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        query = data.get("query", "")
        limit = data.get("limit", 10)
        
        if not query:
            return jsonify({"success": False, "error": "query required"}), 400
        
        import urllib.parse
        encoded_query = urllib.parse.quote(query)
        
        # Search for Fabric server-side mods
        facets = '[["project_type:mod"],["categories:fabric"],["server_side:optional","server_side:required"]]'
        encoded_facets = urllib.parse.quote(facets)
        
        import requests as req
        response = req.get(
            f"https://api.modrinth.com/v2/search?query={encoded_query}&facets={encoded_facets}&limit={limit}",
            timeout=10
        )
        
        if response.status_code != 200:
            return jsonify({"success": False, "error": "Modrinth API error"}), 500
        
        results = response.json()
        
        mods = []
        for hit in results.get("hits", []):
            mods.append({
                "id": hit.get("project_id"),
                "slug": hit.get("slug"),
                "title": hit.get("title"),
                "description": hit.get("description", "")[:200],
                "downloads": hit.get("downloads", 0),
                "icon_url": hit.get("icon_url"),
                "versions": hit.get("versions", [])[-5:]  # Last 5 MC versions
            })
        
        return jsonify({
            "success": True,
            "total": results.get("total_hits", 0),
            "mods": mods
        })
        
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/mods/install", methods=["POST", "OPTIONS"])
def install_mod():
    """
    Install a mod from Modrinth into a server container.
    
    Request body:
    {
        "user_id": "uuid",
        "project_id": "uuid",
        "mod_slug": "lithium"
    }
    """
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        mod_slug = data.get("mod_slug")
        
        if not user_id or not project_id or not mod_slug:
            return jsonify({"success": False, "error": "user_id, project_id, and mod_slug required"}), 400
        
        container_name = get_container_name(user_id, project_id)
        
        # Check container exists
        try:
            container = docker_client.containers.get(container_name)
        except docker.errors.NotFound:
            return jsonify({"success": False, "error": "Server not found"}), 404
        
        # Run the download-mod.sh script inside the container
        result = container.exec_run(
            f"bash -c 'echo y | /home/minecraft/scripts/download-mod.sh {mod_slug}'",
            workdir="/home/minecraft/server",
            environment={
                "MC_VERSION": "1.21.11"
            }
        )
        
        output = result.output.decode('utf-8') if result.output else ""
        
        if result.exit_code != 0:
            return jsonify({
                "success": False,
                "error": "Failed to install mod",
                "output": output
            }), 500
        
        return jsonify({
            "success": True,
            "message": f"Mod {mod_slug} installed",
            "output": output,
            "restart_required": True
        })
        
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/mods/list", methods=["POST", "OPTIONS"])
def list_mods():
    """
    List installed mods in a server container.
    
    Request body:
    {
        "user_id": "uuid",
        "project_id": "uuid"
    }
    """
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        
        if not user_id or not project_id:
            return jsonify({"success": False, "error": "user_id and project_id required"}), 400
        
        container_name = get_container_name(user_id, project_id)
        
        try:
            container = docker_client.containers.get(container_name)
        except docker.errors.NotFound:
            return jsonify({"success": False, "error": "Server not found"}), 404
        
        # List jar files in mods directory
        result = container.exec_run(
            "ls -la /home/minecraft/server/mods/",
            workdir="/home/minecraft/server"
        )
        
        output = result.output.decode('utf-8') if result.output else ""
        
        # Parse the output to get mod names and sizes
        mods = []
        for line in output.split('\n'):
            if '.jar' in line:
                parts = line.split()
                if len(parts) >= 9:
                    size = parts[4]
                    name = ' '.join(parts[8:])
                    mods.append({
                        "name": name,
                        "size": size
                    })
        
        return jsonify({
            "success": True,
            "mods": mods,
            "count": len(mods)
        })
        
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/mods/validate", methods=["POST", "OPTIONS"])
def validate_mods():
    """
    Validate all mods in a server container's mods directory.
    Checks for:
    - Files that are too small (< 1KB) - likely failed downloads
    - Files that contain JSON error messages instead of JAR content
    - Files that don't have valid JAR/ZIP headers (PK magic bytes)
    
    Returns a detailed report of all mods and their status.
    Claude Code should call this AFTER downloading any mod to verify it worked.
    
    Request body:
    {
        "user_id": "uuid",
        "project_id": "uuid"
    }
    """
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        
        if not user_id or not project_id:
            return jsonify({"success": False, "error": "user_id and project_id required"}), 400
        
        container_name = get_container_name(user_id, project_id)
        
        try:
            container = docker_client.containers.get(container_name)
        except docker.errors.NotFound:
            return jsonify({"success": False, "error": "Server not found"}), 404
        
        results = {
            "valid_mods": [],
            "invalid_mods": [],
            "warnings": []
        }
        
        # Get list of jar files with their sizes
        list_result = container.exec_run(
            "find /home/minecraft/server/mods -name '*.jar' -exec stat -c '%n %s' {} \\;",
            workdir="/home/minecraft/server"
        )
        
        if list_result.exit_code != 0:
            return jsonify({"success": True, **results, "summary": {"status": "OK", "total_mods": 0}})
        
        output = list_result.output.decode('utf-8') if list_result.output else ""
        
        for line in output.strip().split('\n'):
            if not line.strip():
                continue
            
            parts = line.rsplit(' ', 1)
            if len(parts) != 2:
                continue
            
            filepath, size_str = parts
            filename = os.path.basename(filepath)
            
            try:
                file_size = int(size_str)
            except ValueError:
                continue
            
            # Check 1: File size (real mods are at least 1KB, usually much larger)
            if file_size < 1000:
                # Read content to see what it is
                read_result = container.exec_run(f"head -c 500 '{filepath}'")
                content = read_result.output.decode('utf-8', errors='ignore') if read_result.output else ""
                
                # Check if it's a JSON error response
                if '{"error"' in content or '"error":' in content:
                    results["invalid_mods"].append({
                        "file": filename,
                        "valid": False,
                        "reason": f"Download failed - file contains error response: {content[:100]}",
                        "size_bytes": file_size,
                        "action": "DELETE - this is not a valid mod file"
                    })
                else:
                    results["invalid_mods"].append({
                        "file": filename,
                        "valid": False,
                        "reason": f"File too small ({file_size} bytes) - likely corrupted or failed download",
                        "size_bytes": file_size,
                        "action": "DELETE - this is not a valid mod file"
                    })
                continue
            
            # Check 2: ZIP/JAR magic bytes (PK = 0x50 0x4B)
            # Use od instead of xxd as xxd may not be available in all containers
            # Wrap in sh -c to handle the pipe correctly
            magic_result = container.exec_run(f"sh -c \"head -c 2 '{filepath}' | od -A n -t x1\"")
            magic = magic_result.output.decode('utf-8').strip().replace(' ', '') if magic_result.output else ""
            
            if magic != '504b':
                read_result = container.exec_run(f"head -c 200 '{filepath}'")
                content = read_result.output.decode('utf-8', errors='ignore') if read_result.output else ""
                results["invalid_mods"].append({
                    "file": filename,
                    "valid": False,
                    "reason": f"Not a valid JAR/ZIP file (missing PK header). Content preview: {content[:100]}",
                    "size_bytes": file_size,
                    "action": "DELETE - this is not a valid mod file"
                })
                continue
            
            # Check 3: Try to read fabric.mod.json for mod metadata
            mod_info = {"id": "unknown", "version": "unknown", "minecraft_version": "unknown"}
            try:
                meta_result = container.exec_run(f"unzip -p '{filepath}' fabric.mod.json 2>/dev/null")
                if meta_result.exit_code == 0 and meta_result.output:
                    mod_json = json.loads(meta_result.output.decode('utf-8'))
                    mod_info["id"] = mod_json.get("id", "unknown")
                    mod_info["version"] = mod_json.get("version", "unknown")
                    depends = mod_json.get("depends", {})
                    mod_info["minecraft_version"] = depends.get("minecraft", "any")
            except:
                pass
            
            results["valid_mods"].append({
                "file": filename,
                "valid": True,
                "size_bytes": file_size,
                "size_human": f"{file_size / 1024:.1f} KB" if file_size < 1024*1024 else f"{file_size / (1024*1024):.1f} MB",
                "mod_id": mod_info["id"],
                "mod_version": mod_info["version"],
                "minecraft_version": mod_info["minecraft_version"]
            })
        
        # Summary
        results["summary"] = {
            "total_mods": len(results["valid_mods"]) + len(results["invalid_mods"]),
            "valid_count": len(results["valid_mods"]),
            "invalid_count": len(results["invalid_mods"]),
            "status": "OK" if len(results["invalid_mods"]) == 0 else "ERRORS_FOUND"
        }
        
        if results["invalid_mods"]:
            results["summary"]["action_required"] = "Delete invalid mods before restarting Minecraft: " + ", ".join([m["file"] for m in results["invalid_mods"]])
        
        return jsonify({"success": True, **results})
        
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/server/restart", methods=["POST", "OPTIONS"])
def restart_server():
    """
    Restart the Minecraft server inside a container.
    Required after installing mods or changing server.properties.
    
    Request body:
    {
        "user_id": "uuid",
        "project_id": "uuid"
    }
    """
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        
        if not user_id or not project_id:
            return jsonify({"success": False, "error": "user_id and project_id required"}), 400
        
        container_name = get_container_name(user_id, project_id)
        
        try:
            container = docker_client.containers.get(container_name)
        except docker.errors.NotFound:
            return jsonify({"success": False, "error": "Server not found"}), 404
        
        # Run restart script
        result = container.exec_run(
            "/home/minecraft/server/restart.sh",
            workdir="/home/minecraft/server"
        )
        
        output = result.output.decode('utf-8') if result.output else ""
        
        return jsonify({
            "success": True,
            "message": "Server restarting",
            "output": output
        })
        
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/server/rebuild", methods=["POST", "OPTIONS"])
def rebuild_server():
    """
    Rebuild server with a different Minecraft version or mod loader.
    This will:
    1. Stop and remove the current container
    2. Optionally backup/preserve world data
    3. Create a new container with the requested version/loader
    
    Request body:
    {
        "user_id": "uuid",
        "project_id": "uuid",
        "mc_version": "1.12.2",
        "mod_loader": "forge",
        "preserve_world": true  // Keep world data (default true)
    }
    
    Note: Mods will NOT be preserved as they are version-specific.
    """
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        mc_version = data.get("mc_version")
        mod_loader = data.get("mod_loader")
        preserve_world = data.get("preserve_world", True)
        
        if not user_id or not project_id:
            return jsonify({"success": False, "error": "user_id and project_id required"}), 400
        
        if not mc_version or not mod_loader:
            return jsonify({"success": False, "error": "mc_version and mod_loader required"}), 400
        
        # Validate version and loader
        if mc_version not in SUPPORTED_VERSIONS:
            return jsonify({
                "success": False, 
                "error": f"Unsupported MC version: {mc_version}",
                "supported_versions": list(SUPPORTED_VERSIONS.keys())
            }), 400
        
        if mod_loader not in SUPPORTED_LOADERS:
            return jsonify({
                "success": False,
                "error": f"Unsupported mod loader: {mod_loader}",
                "supported_loaders": SUPPORTED_LOADERS
            }), 400
        
        # Check if loader is supported for this version
        supported_loaders_for_version = SUPPORTED_VERSIONS[mc_version]["loaders"]
        if mod_loader not in supported_loaders_for_version:
            return jsonify({
                "success": False,
                "error": f"{mod_loader} is not available for MC {mc_version}",
                "available_loaders": supported_loaders_for_version
            }), 400
        
        container_name = get_container_name(user_id, project_id)
        project_dir = get_project_dir(user_id, project_id)
        host_project_dir = get_host_project_dir(user_id, project_id)
        
        # Step 1: Stop and remove existing container
        try:
            container = docker_client.containers.get(container_name)
            print(f"[REBUILD] Stopping container {container_name}...")
            container.stop(timeout=10)
            container.remove()
            print(f"[REBUILD] Container removed")
        except docker.errors.NotFound:
            print(f"[REBUILD] No existing container found")
        
        # Step 2: Handle world data
        world_backup = None
        if preserve_world and os.path.exists(f"{project_dir}/world"):
            print(f"[REBUILD] Preserving world data...")
            # World will be preserved in place, just clear server files
            
        # Step 3: Clear old server files (but keep world if preserving)
        if os.path.exists(project_dir):
            for item in os.listdir(project_dir):
                item_path = os.path.join(project_dir, item)
                if preserve_world and item == "world":
                    continue  # Keep world folder
                if os.path.isdir(item_path):
                    shutil.rmtree(item_path)
                else:
                    os.remove(item_path)
            print(f"[REBUILD] Cleared old server files")
        else:
            os.makedirs(project_dir, exist_ok=True)
        
        # Set permissions
        try:
            os.chmod(project_dir, 0o777)
        except:
            pass
        
        # Step 4: Get/build the image
        image_name = get_image_name(mc_version, mod_loader)
        try:
            docker_client.images.get(image_name)
            print(f"[REBUILD] Image {image_name} found")
        except docker.errors.ImageNotFound:
            print(f"[REBUILD] Building image {image_name}...")
            if not build_server_image(mc_version, mod_loader):
                return jsonify({
                    "success": False, 
                    "error": f"Failed to build server image for MC {mc_version} with {mod_loader}"
                }), 500
        
        # Step 5: Get available port
        port = get_available_port()
        
        # Step 6: Create new container
        print(f"[REBUILD] Creating new container with {mc_version} {mod_loader}...")
        container = docker_client.containers.run(
            image_name,
            name=container_name,
            detach=True,
            ports={"25565/tcp": port},
            volumes={
                host_project_dir: {"bind": "/home/minecraft/server", "mode": "rw"}
            },
            environment={
                "MC_VERSION": mc_version,
                "MOD_LOADER": mod_loader,
                "ANTHROPIC_BASE_URL": ANTHROPIC_BASE_URL,
                "ANTHROPIC_API_KEY": ANTHROPIC_API_KEY,
            },
            labels={
                "user_id": user_id,
                "project_id": project_id,
                "mc_version": mc_version,
                "mod_loader": mod_loader,
            },
            mem_limit="4g",
            cpu_period=100000,
            cpu_quota=200000,
        )
        
        # Generate dynamic CLAUDE.md for the new version/loader
        try:
            claude_md_content = generate_claude_md(mc_version, mod_loader)
            claude_md_path = os.path.join(project_dir, "CLAUDE.md")
            with open(claude_md_path, 'w') as f:
                f.write(claude_md_content)
            print(f"[REBUILD] Generated CLAUDE.md for {mc_version} {mod_loader}")
        except Exception as e:
            print(f"[REBUILD] Warning: Failed to generate CLAUDE.md: {e}")
        
        print(f"[REBUILD] New container created: {container.id}")
        
        return jsonify({
            "success": True,
            "message": f"Server rebuilt with MC {mc_version} and {mod_loader}",
            "container_id": container.id,
            "container_name": container_name,
            "port": port,
            "mc_version": mc_version,
            "mod_loader": mod_loader,
            "world_preserved": preserve_world,
            "status": "starting",
            "note": "Server is starting. Wait ~30 seconds for it to be ready. Mods need to be reinstalled."
        })
        
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/files/list", methods=["POST", "OPTIONS"])
def list_files():
    """
    List files in a directory inside the server container.
    Only shows files/folders needed to replicate the server:
    - mods/ (installed mods)
    - config/ (mod configurations)
    - world/datapacks/ (custom datapacks)
    - server.properties (server settings)
    - ops.json (operators)
    - whitelist.json (whitelist)
    
    Request body:
    {
        "user_id": "uuid",
        "project_id": "uuid",
        "path": "relative/path"  // Optional, defaults to root
    }
    """
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        path = data.get("path", "")
        
        if not user_id or not project_id:
            return jsonify({"success": False, "error": "user_id and project_id required"}), 400
        
        container_name = get_container_name(user_id, project_id)
        
        try:
            container = docker_client.containers.get(container_name)
        except docker.errors.NotFound:
            return jsonify({"success": False, "error": "Server not found"}), 404
        
        # Define allowed paths for server replication
        allowed_root_items = {
            'mods': 'folder',
            'config': 'folder',
            'world': 'folder',  # Only for accessing datapacks
            'server.properties': 'file',
            'ops.json': 'file',
            'whitelist.json': 'file',
        }
        
        # Build full path
        base_path = "/home/minecraft/server"
        full_path = f"{base_path}/{path}" if path else base_path
        
        items = []
        
        if not path:
            # Root level - only show allowed items
            for name, item_type in allowed_root_items.items():
                src_path = f"{base_path}/{name}"
                check_result = container.exec_run(f"test -e '{src_path}'")
                if check_result.exit_code == 0:
                    if item_type == 'file':
                        size_result = container.exec_run(f"stat -c %s '{src_path}'")
                        size = int(size_result.output.decode('utf-8').strip()) if size_result.exit_code == 0 else 0
                        items.append({
                            "name": name,
                            "type": "file",
                            "size": size,
                            "modified": ""
                        })
                    else:
                        items.append({
                            "name": name,
                            "type": "folder",
                            "size": None,
                            "modified": ""
                        })
        elif path == 'world':
            # Inside world folder - only show datapacks
            datapacks_path = f"{base_path}/world/datapacks"
            check_result = container.exec_run(f"test -d '{datapacks_path}'")
            if check_result.exit_code == 0:
                items.append({
                    "name": "datapacks",
                    "type": "folder",
                    "size": None,
                    "modified": ""
                })
        else:
            # Inside allowed subdirectories - show all contents
            # Validate path is within allowed directories
            path_parts = path.split('/')
            root_dir = path_parts[0] if path_parts else ''
            
            # Only allow browsing inside these directories
            if root_dir not in ['mods', 'config', 'world']:
                return jsonify({"success": False, "error": "Access denied"}), 403
            
            # For world, only allow world/datapacks
            if root_dir == 'world' and (len(path_parts) < 2 or path_parts[1] != 'datapacks'):
                if path != 'world':
                    return jsonify({"success": False, "error": "Access denied"}), 403
            
            # List directory contents
            cmd = f"find '{full_path}' -maxdepth 1 -mindepth 1 -printf '%f\\t%y\\t%s\\t%T@\\n' 2>/dev/null | sort"
            result = container.exec_run(["sh", "-c", cmd])
            
            if result.exit_code == 0:
                output = result.output.decode('utf-8').strip()
                if output:
                    for line in output.split('\n'):
                        if not line.strip():
                            continue
                        parts = line.split('\t')
                        if len(parts) >= 4:
                            name, file_type, size, mtime = parts[0], parts[1], parts[2], parts[3]
                            items.append({
                                "name": name,
                                "type": "folder" if file_type == 'd' else "file",
                                "size": int(size) if file_type == 'f' else None,
                                "modified": mtime
                            })
        
        # Sort: folders first, then files
        items.sort(key=lambda x: (0 if x['type'] == 'folder' else 1, x['name'].lower()))
        
        return jsonify({"success": True, "items": items, "path": path})
        
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/files/read", methods=["POST", "OPTIONS"])
def read_file():
    """
    Read file contents from the server container.
    Only allows reading files needed for server replication.
    
    Request body:
    {
        "user_id": "uuid",
        "project_id": "uuid",
        "path": "relative/path/to/file"
    }
    """
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        path = data.get("path", "")
        
        if not user_id or not project_id or not path:
            return jsonify({"success": False, "error": "user_id, project_id, and path required"}), 400
        
        # Validate path is within allowed directories
        path_parts = path.split('/')
        root_item = path_parts[0] if path_parts else ''
        
        allowed_files = ['server.properties', 'ops.json', 'whitelist.json']
        allowed_dirs = ['mods', 'config']
        
        # Check if it's an allowed root file
        is_allowed = root_item in allowed_files
        # Check if it's inside an allowed directory
        is_allowed = is_allowed or root_item in allowed_dirs
        # Check if it's inside world/datapacks
        is_allowed = is_allowed or (root_item == 'world' and len(path_parts) >= 2 and path_parts[1] == 'datapacks')
        
        if not is_allowed:
            return jsonify({"success": False, "error": "Access denied"}), 403
        
        container_name = get_container_name(user_id, project_id)
        
        try:
            container = docker_client.containers.get(container_name)
        except docker.errors.NotFound:
            return jsonify({"success": False, "error": "Server not found"}), 404
        
        # Build full path
        base_path = "/home/minecraft/server"
        full_path = f"{base_path}/{path}"
        
        # Get file size first
        size_result = container.exec_run(f"stat -c %s '{full_path}'")
        if size_result.exit_code != 0:
            return jsonify({"success": False, "error": "File not found"}), 404
        
        file_size = int(size_result.output.decode('utf-8').strip())
        
        # Check if binary (jar, png, etc.)
        binary_extensions = ['.jar', '.png', '.jpg', '.jpeg', '.gif', '.zip', '.gz', '.tar', '.class', '.dat', '.nbt', '.mca']
        is_binary = any(path.lower().endswith(ext) for ext in binary_extensions)
        
        if is_binary:
            return jsonify({
                "success": True,
                "content": f"[Binary file - {file_size} bytes]",
                "size": file_size,
                "binary": True
            })
        
        # Limit file size for reading
        max_size = 500 * 1024  # 500KB
        if file_size > max_size:
            # Read first part only
            result = container.exec_run(f"head -c {max_size} '{full_path}'")
            content = result.output.decode('utf-8', errors='replace')
            content += f"\n\n... [File truncated - {file_size} bytes total]"
        else:
            result = container.exec_run(f"cat '{full_path}'")
            content = result.output.decode('utf-8', errors='replace')
        
        return jsonify({
            "success": True,
            "content": content,
            "size": file_size,
            "binary": False
        })
        
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/files/download", methods=["GET", "OPTIONS"])
def download_file():
    """
    Download a single file from the server container.
    Only allows downloading files needed for server replication.
    
    Query params:
    - user_id: uuid
    - project_id: uuid
    - path: relative/path/to/file
    """
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        user_id = request.args.get("user_id")
        project_id = request.args.get("project_id")
        path = request.args.get("path", "")
        
        if not user_id or not project_id or not path:
            return jsonify({"success": False, "error": "user_id, project_id, and path required"}), 400
        
        # Validate path is within allowed directories
        path_parts = path.split('/')
        root_item = path_parts[0] if path_parts else ''
        
        allowed_files = ['server.properties', 'ops.json', 'whitelist.json']
        allowed_dirs = ['mods', 'config']
        
        # Check if it's an allowed root file
        is_allowed = root_item in allowed_files
        # Check if it's inside an allowed directory
        is_allowed = is_allowed or root_item in allowed_dirs
        # Check if it's inside world/datapacks
        is_allowed = is_allowed or (root_item == 'world' and len(path_parts) >= 2 and path_parts[1] == 'datapacks')
        
        if not is_allowed:
            return jsonify({"success": False, "error": "Access denied"}), 403
        
        container_name = get_container_name(user_id, project_id)
        
        try:
            container = docker_client.containers.get(container_name)
        except docker.errors.NotFound:
            return jsonify({"success": False, "error": "Server not found"}), 404
        
        # Build full path
        base_path = "/home/minecraft/server"
        full_path = f"{base_path}/{path}"
        
        # Get file contents
        result = container.exec_run(f"cat '{full_path}'")
        if result.exit_code != 0:
            return jsonify({"success": False, "error": "File not found"}), 404
        
        filename = os.path.basename(path)
        
        # Determine content type
        content_type = 'application/octet-stream'
        if filename.endswith('.json'):
            content_type = 'application/json'
        elif filename.endswith('.properties'):
            content_type = 'text/plain'
        elif filename.endswith('.txt') or filename.endswith('.md'):
            content_type = 'text/plain'
        elif filename.endswith('.mcfunction'):
            content_type = 'text/plain'
        
        return Response(
            result.output,
            mimetype=content_type,
            headers={
                'Content-Disposition': f'attachment; filename={filename}',
                'Access-Control-Allow-Origin': '*'
            }
        )
        
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/files/download-all", methods=["GET", "OPTIONS"])
def download_all_files():
    """
    Download all server replication files as a ZIP archive.
    Only includes files needed to replicate the server elsewhere.
    
    Query params:
    - user_id: uuid
    - project_id: uuid
    """
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        user_id = request.args.get("user_id")
        project_id = request.args.get("project_id")
        
        if not user_id or not project_id:
            return jsonify({"success": False, "error": "user_id and project_id required"}), 400
        
        container_name = get_container_name(user_id, project_id)
        
        try:
            container = docker_client.containers.get(container_name)
        except docker.errors.NotFound:
            return jsonify({"success": False, "error": "Server not found"}), 404
        
        # Create temp directory for zip
        with tempfile.TemporaryDirectory() as temp_dir:
            zip_name = f"minecraft-server-{project_id[:8]}"
            zip_path = os.path.join(temp_dir, f"{zip_name}.zip")
            
            # Copy files from container to temp directory
            export_dir = os.path.join(temp_dir, "export")
            os.makedirs(export_dir)
            
            # Only copy files needed for server replication
            files_to_copy = [
                ("world/datapacks", "datapacks"),
                ("mods", "mods"),
                ("config", "config"),
                ("server.properties", "server.properties"),
                ("ops.json", "ops.json"),
                ("whitelist.json", "whitelist.json"),
            ]
            
            for src, dst in files_to_copy:
                src_path = f"/home/minecraft/server/{src}"
                dst_path = os.path.join(export_dir, dst)
                
                # Check if file/dir exists in container
                check_result = container.exec_run(f"test -e {src_path}")
                if check_result.exit_code == 0:
                    try:
                        subprocess.run(
                            ["docker", "cp", f"{container_name}:{src_path}", dst_path],
                            check=True,
                            capture_output=True
                        )
                    except subprocess.CalledProcessError:
                        pass
            
            # Create zip file
            shutil.make_archive(
                os.path.join(temp_dir, zip_name),
                'zip',
                export_dir
            )
            
            # Read zip file and return
            with open(zip_path, 'rb') as f:
                zip_data = f.read()
            
            return Response(
                zip_data,
                mimetype='application/zip',
                headers={
                    'Content-Disposition': f'attachment; filename={zip_name}.zip',
                    'Content-Length': str(len(zip_data)),
                    'Access-Control-Allow-Origin': '*'
                }
            )
    
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, threaded=True)


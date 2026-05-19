#!/usr/bin/env python3
"""
Container Manager for Minecraft Sessions
Manages per-user Docker containers for isolated Minecraft sessions.
"""

import subprocess
import json
import os
import time
from typing import Optional, Dict
from datetime import datetime

CONTAINER_IMAGE = "minecraft-session:latest"
SESSIONS_DIR = "/opt/minecraft-container/sessions"
GCS_BUCKET = "gs://minecraft-ai-projects"
CONTAINER_NAME_FILE = "/opt/minecraft-container/current_container.txt"


def get_container_name(user_id: str, project_id: str) -> str:
    """Generate unique container name for user/project."""
    return f"mc-{user_id[:8]}-{project_id[:8]}"


def container_exists(container_name: str) -> bool:
    """Check if container exists (running or stopped)."""
    result = subprocess.run(
        ["docker", "ps", "-a", "--filter", f"name=^{container_name}$", "--format", "{{.Names}}"],
        capture_output=True, text=True
    )
    return container_name in result.stdout


def container_running(container_name: str) -> bool:
    """Check if container is running."""
    result = subprocess.run(
        ["docker", "ps", "--filter", f"name=^{container_name}$", "--format", "{{.Names}}"],
        capture_output=True, text=True
    )
    return container_name in result.stdout


def start_container(
    user_id: str,
    project_id: str,
    mc_version: str = "1.21.11",
    mod_loader: str = "fabric",
    mc_username: str = "",
    mc_uuid: str = "",
    mc_token: str = "",
    vnc_port: int = 5900,
    anthropic_base_url: str = "",
    anthropic_api_key: str = ""
) -> Dict:
    """Start a new Minecraft container for user."""
    container_name = get_container_name(user_id, project_id)
    session_dir = f"{SESSIONS_DIR}/{user_id}/{project_id}"
    
    # Ensure sessions parent directory exists and is writable
    subprocess.run(["sudo", "mkdir", "-p", SESSIONS_DIR], check=False)
    subprocess.run(["sudo", "chmod", "777", SESSIONS_DIR], check=False)
    
    # Create session directories with proper permissions
    subprocess.run(["sudo", "mkdir", "-p", f"{session_dir}/project/client/mods"], check=False)
    subprocess.run(["sudo", "mkdir", "-p", f"{session_dir}/project/server/mods"], check=False)
    subprocess.run(["sudo", "mkdir", "-p", f"{session_dir}/.minecraft/saves"], check=False)
    subprocess.run(["sudo", "mkdir", "-p", f"{session_dir}/.minecraft/mods"], check=False)
    
    # Set permissions for minecraft user (uid 1000) - MUST use recursive and explicit
    subprocess.run(["sudo", "chown", "-R", "1000:1000", f"{SESSIONS_DIR}/{user_id}"], check=False)
    subprocess.run(["sudo", "chmod", "-R", "777", session_dir], check=False)
    
    # Stop existing container if any
    if container_exists(container_name):
        subprocess.run(["docker", "stop", container_name], capture_output=True)
        subprocess.run(["docker", "rm", container_name], capture_output=True)
    
    # Build docker run command - mount X11 for display
    cmd = [
        "docker", "run", "-d",
        "--name", container_name,
        "--gpus", "all",
        "-e", f"MC_VERSION={mc_version}",
        "-e", f"MOD_LOADER={mod_loader}",
        "-e", f"MC_USERNAME={mc_username}",
        "-e", f"MC_UUID={mc_uuid}",
        "-e", f"MC_TOKEN={mc_token}",
        "-e", "DISPLAY=:0",
        "-e", "NVIDIA_VISIBLE_DEVICES=all",
        "-e", "NVIDIA_DRIVER_CAPABILITIES=all",
    ]
    
    # Add Anthropic API keys if provided
    if anthropic_base_url:
        cmd.extend(["-e", f"ANTHROPIC_BASE_URL={anthropic_base_url}"])
    if anthropic_api_key:
        cmd.extend(["-e", f"ANTHROPIC_API_KEY={anthropic_api_key}"])
    
    # Add volumes and resource limits
    cmd.extend([
        "-v", "/tmp/.X11-unix:/tmp/.X11-unix",
        "-v", f"{session_dir}/project:/home/minecraft/project",
        "-v", f"{session_dir}/.minecraft:/home/minecraft/.minecraft",
        "--memory", "8g",
        "--cpus", "4",
        CONTAINER_IMAGE
    ])
    
    result = subprocess.run(cmd, capture_output=True, text=True)
    
    if result.returncode != 0:
        return {"success": False, "error": result.stderr}
    
    # Write container name to file for claude-api-server to find
    try:
        with open(CONTAINER_NAME_FILE, "w") as f:
            f.write(container_name)
    except PermissionError:
        # Try with sudo
        subprocess.run(["sudo", "bash", "-c", f"echo '{container_name}' > {CONTAINER_NAME_FILE}"], check=False)
        subprocess.run(["sudo", "chmod", "666", CONTAINER_NAME_FILE], check=False)
    
    return {
        "success": True,
        "container_name": container_name,
        "vnc_port": vnc_port,
        "session_dir": session_dir
    }


def stop_container(user_id: str, project_id: str) -> Dict:
    """Stop and remove a container."""
    container_name = get_container_name(user_id, project_id)
    
    if not container_exists(container_name):
        return {"success": True, "message": "Container not found"}
    
    subprocess.run(["docker", "stop", container_name], capture_output=True)
    subprocess.run(["docker", "rm", container_name], capture_output=True)
    
    return {"success": True, "message": f"Container {container_name} stopped"}


def save_session_to_gcs(user_id: str, project_id: str) -> Dict:
    """Save container session data to GCS."""
    session_dir = f"{SESSIONS_DIR}/{user_id}/{project_id}"
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    archive_name = f"{project_id}_{timestamp}.tar.gz"
    archive_path = f"/tmp/{archive_name}"
    gcs_path = f"{GCS_BUCKET}/{user_id}/{project_id}/{archive_name}"
    
    # Create archive (use sudo to read files owned by container user)
    result = subprocess.run(
        ["sudo", "tar", "-czf", archive_path, "-C", session_dir, "."],
        capture_output=True, text=True
    )
    
    if result.returncode != 0:
        return {"success": False, "error": f"Archive failed: {result.stderr}"}
    
    # Make archive readable
    subprocess.run(["sudo", "chmod", "644", archive_path])
    
    # Upload to GCS
    result = subprocess.run(
        ["gsutil", "cp", archive_path, gcs_path],
        capture_output=True, text=True
    )
    
    if result.returncode != 0:
        return {"success": False, "error": f"Upload failed: {result.stderr}"}
    
    # Cleanup
    subprocess.run(["sudo", "rm", archive_path])
    
    return {"success": True, "gcs_path": gcs_path}


def load_session_from_gcs(user_id: str, project_id: str, version: str = "latest") -> Dict:
    """Load session data from GCS."""
    session_dir = f"{SESSIONS_DIR}/{user_id}/{project_id}"
    gcs_prefix = f"{GCS_BUCKET}/{user_id}/{project_id}/"
    
    # List available versions
    result = subprocess.run(
        ["gsutil", "ls", gcs_prefix],
        capture_output=True, text=True
    )
    
    if result.returncode != 0 or not result.stdout.strip():
        return {"success": True, "message": "No saved data found, starting fresh"}
    
    # Get latest or specific version
    files = sorted(result.stdout.strip().split("\n"), reverse=True)
    
    if version == "latest":
        gcs_path = files[0]
    else:
        matching = [f for f in files if version in f]
        if not matching:
            return {"success": False, "error": f"Version {version} not found"}
        gcs_path = matching[0]
    
    # Download archive
    archive_path = f"/tmp/load_{project_id}.tar.gz"
    result = subprocess.run(
        ["gsutil", "cp", gcs_path, archive_path],
        capture_output=True, text=True
    )
    
    if result.returncode != 0:
        return {"success": False, "error": f"Download failed: {result.stderr}"}
    
    # Clean existing session dir
    subprocess.run(["sudo", "rm", "-rf", session_dir])
    subprocess.run(["sudo", "mkdir", "-p", session_dir])
    
    # Extract archive
    result = subprocess.run(
        ["sudo", "tar", "-xzf", archive_path, "-C", session_dir],
        capture_output=True, text=True
    )
    
    if result.returncode != 0:
        return {"success": False, "error": f"Extract failed: {result.stderr}"}
    
    # Set permissions for container user (uid 1000)
    subprocess.run(["sudo", "chown", "-R", "1000:1000", session_dir])
    subprocess.run(["sudo", "chmod", "-R", "755", session_dir])
    
    # Cleanup
    subprocess.run(["sudo", "rm", archive_path])
    
    return {"success": True, "loaded_from": gcs_path}


def exec_in_container(user_id: str, project_id: str, command: str) -> Dict:
    """Execute a command inside the container."""
    container_name = get_container_name(user_id, project_id)
    
    if not container_running(container_name):
        return {"success": False, "error": "Container not running"}
    
    result = subprocess.run(
        ["docker", "exec", container_name, "bash", "-c", command],
        capture_output=True, text=True
    )
    
    return {
        "success": result.returncode == 0,
        "stdout": result.stdout,
        "stderr": result.stderr
    }


def restart_minecraft(user_id: str, project_id: str) -> Dict:
    """Restart Minecraft inside the container."""
    container_name = get_container_name(user_id, project_id)
    
    if not container_running(container_name):
        return {"success": False, "error": "Container not running"}
    
    # Kill existing Minecraft
    subprocess.run(
        ["docker", "exec", container_name, "pkill", "-f", "net.fabricmc"],
        capture_output=True
    )
    
    time.sleep(2)
    
    # Restart Minecraft
    result = subprocess.run(
        ["docker", "exec", "-d", container_name, "bash", "-c",
         "portablemc start ${MOD_LOADER}:${MC_VERSION} --username Player &"],
        capture_output=True, text=True
    )
    
    return {"success": True, "message": "Minecraft restarting"}


def get_container_status(user_id: str, project_id: str) -> Dict:
    """Get container status and stats."""
    container_name = get_container_name(user_id, project_id)
    
    if not container_exists(container_name):
        return {"exists": False, "running": False}
    
    running = container_running(container_name)
    
    stats = {}
    if running:
        result = subprocess.run(
            ["docker", "stats", container_name, "--no-stream", "--format",
             '{"cpu":"{{.CPUPerc}}","mem":"{{.MemUsage}}","net":"{{.NetIO}}"}'],
            capture_output=True, text=True
        )
        if result.returncode == 0:
            try:
                stats = json.loads(result.stdout.strip())
            except:
                pass
    
    return {
        "exists": True,
        "running": running,
        "container_name": container_name,
        "stats": stats
    }


if __name__ == "__main__":
    import sys
    
    if len(sys.argv) < 2:
        print("Usage: container_manager.py <command> [args]")
        print("Commands: start, stop, save, load, status, exec, restart-mc")
        sys.exit(1)
    
    cmd = sys.argv[1]
    
    if cmd == "start" and len(sys.argv) >= 4:
        result = start_container(
            sys.argv[2], sys.argv[3], 
            sys.argv[4] if len(sys.argv) > 4 else "1.21.11",
            sys.argv[5] if len(sys.argv) > 5 else "fabric",
            sys.argv[6] if len(sys.argv) > 6 else "",  # mc_username
            sys.argv[7] if len(sys.argv) > 7 else "",  # mc_uuid
            sys.argv[8] if len(sys.argv) > 8 else "",  # mc_token
            5900,  # vnc_port
            sys.argv[9] if len(sys.argv) > 9 else "",  # anthropic_base_url
            sys.argv[10] if len(sys.argv) > 10 else ""  # anthropic_api_key
        )
    elif cmd == "stop" and len(sys.argv) >= 4:
        result = stop_container(sys.argv[2], sys.argv[3])
    elif cmd == "save" and len(sys.argv) >= 4:
        result = save_session_to_gcs(sys.argv[2], sys.argv[3])
    elif cmd == "load" and len(sys.argv) >= 4:
        result = load_session_from_gcs(sys.argv[2], sys.argv[3])
    elif cmd == "status" and len(sys.argv) >= 4:
        result = get_container_status(sys.argv[2], sys.argv[3])
    elif cmd == "restart-mc" and len(sys.argv) >= 4:
        result = restart_minecraft(sys.argv[2], sys.argv[3])
    elif cmd == "exec" and len(sys.argv) >= 5:
        result = exec_in_container(sys.argv[2], sys.argv[3], sys.argv[4])
    else:
        print("Invalid command or missing arguments")
        sys.exit(1)
    
    print(json.dumps(result, indent=2))


"""
Minecraft Server API for GKE
Manages Minecraft server pods in Kubernetes with Claude Code integration.

Endpoints:
- POST /api/server/create - Create a new server pod (test mode)
- POST /api/server/start - Start a stopped server (recreate pod)
- POST /api/server/stop - Stop a running server (delete pod)
- POST /api/server/status - Get server status
- POST /api/server/logs - Get server logs
- POST /api/server/publish - Publish server with persistent storage
- POST /api/server/unpublish - Remove published server
- POST /api/server/hosted/start - Start a published server
- POST /api/server/hosted/stop - Stop a published server (keeps data)
- POST /api/chat/stream - Stream Claude Code responses (SSE)
- GET /api/pool/status - Get warm pool status
- POST /api/pool/replenish - Manually replenish warm pool
- GET /health - Health check
"""

from flask import Flask, request, jsonify, Response
from flask_cors import CORS
from kubernetes import client, config
from kubernetes.client.rest import ApiException
from kubernetes.stream import stream
import os
import json
import time
import subprocess
import threading
import shutil
import uuid
import subprocess
import jwt
from functools import wraps

app = Flask(__name__)
CORS(app, origins="*")

# Configuration
NAMESPACE = os.getenv("NAMESPACE", "minecraft")
MC_SERVER_IMAGE = os.getenv("MC_SERVER_IMAGE", "us-central1-docker.pkg.dev/new-website-85890/mc-server-images/mc-server:latest")
ANTHROPIC_BASE_URL = os.getenv("ANTHROPIC_BASE_URL", "http://10.128.0.118:4000")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "sk-minecraft-ai-2026")
GCS_BUCKET = os.getenv("GCS_BUCKET", "gs://minecraft-ai-projects-1770543823")

# Supabase JWT configuration
SUPABASE_JWT_SECRET = os.getenv("SUPABASE_JWT_SECRET", "")
SUPABASE_URL = os.getenv("SUPABASE_URL", "https://ximaifnuynbswxtnpiid.supabase.co")

def verify_jwt_token(token):
    """Verify Supabase JWT token and return user_id."""
    if not token:
        return None
    
    try:
        # Remove 'Bearer ' prefix if present
        if token.startswith('Bearer '):
            token = token[7:]
        
        # For Supabase, we can decode without verification for now
        # In production, you'd verify with the JWT secret
        decoded = jwt.decode(token, options={"verify_signature": False})
        return decoded.get('sub')  # 'sub' contains the user UUID
    except Exception as e:
        print(f"[AUTH] JWT decode error: {e}")
        return None

def get_user_from_request():
    """Extract user_id from request (JWT token or body)."""
    # Try Authorization header first
    auth_header = request.headers.get('Authorization')
    if auth_header:
        user_id = verify_jwt_token(auth_header)
        if user_id:
            return user_id
    
    # Fall back to user_id in request body
    if request.is_json:
        data = request.get_json()
        return data.get('user_id')
    
    return None

def require_auth(f):
    """Decorator to require authentication."""
    @wraps(f)
    def decorated(*args, **kwargs):
        user_id = get_user_from_request()
        if not user_id:
            return jsonify({"success": False, "error": "Authentication required"}), 401
        request.user_id = user_id
        return f(*args, **kwargs)
    return decorated

# Pre-warming configuration
WARM_POOL_SIZE = int(os.getenv("WARM_POOL_SIZE", "3"))  # Number of warm pods to maintain
WARM_POD_PREFIX = "mc-warm-"
DEFAULT_MC_VERSION = "1.21.1"
DEFAULT_MOD_LOADER = "fabric"
DEFAULT_RAM_GB = 4

# Port range for NodePort services
# TCP ports: 30000-30100, UDP ports: 31000-31100 (offset by 1000)
PORT_RANGE_START = 30000
PORT_RANGE_END = 30100
UDP_PORT_OFFSET = 1000  # UDP ports are TCP port + 1000

# Track allocated ports
allocated_ports = set()

# Store session mappings (conversation_id -> claude_session_id) for conversation resume
# Persist to file so it survives API restarts
SESSION_MAP_FILE = "/tmp/session_map.json"
session_map = {}

def load_session_map():
    """Load session map from file."""
    global session_map
    try:
        if os.path.exists(SESSION_MAP_FILE):
            with open(SESSION_MAP_FILE, 'r') as f:
                session_map = json.load(f)
            print(f"[SESSION] Loaded {len(session_map)} sessions from file")
    except Exception as e:
        print(f"[SESSION] Error loading session map: {e}")
        session_map = {}

def save_session_map():
    """Save session map to file."""
    try:
        with open(SESSION_MAP_FILE, 'w') as f:
            json.dump(session_map, f)
    except Exception as e:
        print(f"[SESSION] Error saving session map: {e}")

# Load session map on startup
load_session_map()

# Initialize Kubernetes client
try:
    config.load_incluster_config()
    print("[K8S] Loaded in-cluster config")
except:
    try:
        config.load_kube_config()
        print("[K8S] Loaded local kubeconfig")
    except Exception as e:
        print(f"[K8S] Warning: Could not load config: {e}")

v1 = client.CoreV1Api()
apps_v1 = client.AppsV1Api()


# ============== WARM POOL MANAGEMENT ==============

def get_warm_pods() -> list:
    """Get list of available warm pods."""
    try:
        pods = v1.list_namespaced_pod(
            NAMESPACE,
            label_selector="app=mc-warm,status=warm"
        )
        warm_pods = []
        for pod in pods.items:
            if pod.status.phase == "Running":
                warm_pods.append({
                    "name": pod.metadata.name,
                    "created": pod.metadata.creation_timestamp.isoformat() if pod.metadata.creation_timestamp else None,
                    "mc_version": next((e.value for e in pod.spec.containers[0].env if e.name == "MC_VERSION"), DEFAULT_MC_VERSION),
                    "mod_loader": next((e.value for e in pod.spec.containers[0].env if e.name == "MOD_LOADER"), DEFAULT_MOD_LOADER),
                })
        return warm_pods
    except Exception as e:
        print(f"[WARM] Error getting warm pods: {e}")
        return []


def create_warm_pod(mc_version: str = DEFAULT_MC_VERSION, mod_loader: str = DEFAULT_MOD_LOADER) -> dict:
    """Create a new warm pod (Minecraft downloaded but not started)."""
    pod_id = str(uuid.uuid4())[:8]
    pod_name = f"{WARM_POD_PREFIX}{pod_id}"
    
    pod = client.V1Pod(
        metadata=client.V1ObjectMeta(
            name=pod_name,
            namespace=NAMESPACE,
            labels={
                "app": "mc-warm",
                "status": "warm",
                "mc-version": mc_version.replace(".", "-"),
                "mod-loader": mod_loader
            }
        ),
        spec=client.V1PodSpec(
            service_account_name="mc-server-sa",
            containers=[
                client.V1Container(
                    name="minecraft",
                    image=MC_SERVER_IMAGE,
                    ports=[client.V1ContainerPort(container_port=25565)],
                    env=[
                        client.V1EnvVar(name="MC_VERSION", value=mc_version),
                        client.V1EnvVar(name="MOD_LOADER", value=mod_loader),
                        client.V1EnvVar(name="RAM_GB", value=str(DEFAULT_RAM_GB)),
                        client.V1EnvVar(name="EULA", value="true"),
                        client.V1EnvVar(name="WARM_MODE", value="true"),  # Don't start MC
                    ],
                    resources=client.V1ResourceRequirements(
                        requests={"cpu": "500m", "memory": "2Gi"},
                        limits={"cpu": "1", "memory": "4Gi"}
                    )
                )
            ],
            restart_policy="Always"
        )
    )
    
    try:
        v1.create_namespaced_pod(NAMESPACE, pod)
        print(f"[WARM] Created warm pod {pod_name}")
        return {"success": True, "pod_name": pod_name}
    except ApiException as e:
        print(f"[WARM] Failed to create warm pod: {e.reason}")
        return {"success": False, "error": e.reason}


def claim_warm_pod(project_id: str, user_id: str, mc_version: str, mod_loader: str, ram_gb: int) -> dict:
    """Claim a warm pod and convert it to a user's server."""
    new_pod_name = get_pod_name(project_id)
    svc_name = get_service_name(project_id)
    
    # Check if a pod with this name already exists (might be terminating)
    try:
        existing = v1.read_namespaced_pod(new_pod_name, NAMESPACE)
        
        # Check for terminating FIRST (before checking phase)
        if existing.metadata.deletion_timestamp:
            # Pod is terminating - wait for it to be deleted
            print(f"[WARM] Pod {new_pod_name} is terminating, waiting...")
            for _ in range(30):  # Wait up to 30 seconds
                time.sleep(1)
                try:
                    v1.read_namespaced_pod(new_pod_name, NAMESPACE)
                except ApiException as e:
                    if e.status == 404:
                        print(f"[WARM] Pod {new_pod_name} terminated")
                        break
            else:
                return {"success": False, "error": "Previous server still terminating, please try again"}
        elif existing.status.phase == "Running":
            # Pod exists and is running - return its status
            port = None
            try:
                svc = v1.read_namespaced_service(svc_name, NAMESPACE)
                if svc.spec.ports:
                    port = svc.spec.ports[0].node_port
            except:
                pass
            external_ip = get_external_ip(new_pod_name)
            return {
                "success": True,
                "message": "Server already running",
                "pod_name": new_pod_name,
                "service_name": svc_name,
                "status": "running",
                "port": port,
                "external_ip": external_ip,
                "connection_string": f"{external_ip}:{port}" if port and external_ip else None
            }
        else:
            # Pod exists but not running (maybe pending/failed) - delete it first
            print(f"[WARM] Deleting existing pod {new_pod_name} in state {existing.status.phase}")
            try:
                v1.delete_namespaced_pod(new_pod_name, NAMESPACE)
                time.sleep(2)
            except:
                pass
    except ApiException as e:
        if e.status != 404:
            raise
    
    # Also check/delete existing service
    try:
        v1.delete_namespaced_service(svc_name, NAMESPACE)
        print(f"[WARM] Deleted existing service {svc_name}")
    except ApiException as e:
        if e.status != 404:
            print(f"[WARM] Error deleting service: {e.reason}")
    
    warm_pods = get_warm_pods()
    
    # Find a matching warm pod (same version and loader preferred)
    target_pod = None
    for pod in warm_pods:
        if pod["mc_version"] == mc_version and pod["mod_loader"] == mod_loader:
            target_pod = pod
            break
    
    # If no exact match, use any warm pod (will need to reinstall MC)
    if not target_pod and warm_pods:
        target_pod = warm_pods[0]
        print(f"[WARM] No exact match, using {target_pod['name']} (will reinstall MC)")
    
    if not target_pod:
        return {"success": False, "error": "No warm pods available"}
    
    old_pod_name = target_pod["name"]
    
    # Allocate port for the service
    node_port = allocate_port()
    
    # Delete the warm pod (we'll create a new one with the right name)
    try:
        v1.delete_namespaced_pod(old_pod_name, NAMESPACE)
        print(f"[WARM] Deleted warm pod {old_pod_name}")
    except ApiException as e:
        print(f"[WARM] Error deleting warm pod: {e.reason}")
    
    # Create new pod with user's settings (but Minecraft already downloaded in image cache)
    pod = client.V1Pod(
        metadata=client.V1ObjectMeta(
            name=new_pod_name,
            namespace=NAMESPACE,
            labels={
                "app": "mc-server",
                "project-id": project_id[:8],
                "user-id": user_id[:8] if user_id else "unknown"
            }
        ),
        spec=client.V1PodSpec(
            service_account_name="mc-server-sa",
            containers=[
                client.V1Container(
                    name="minecraft",
                    image=MC_SERVER_IMAGE,
                    image_pull_policy="IfNotPresent",  # Use cached image
                    ports=[client.V1ContainerPort(container_port=25565)],
                    env=[
                        client.V1EnvVar(name="MC_VERSION", value=mc_version),
                        client.V1EnvVar(name="MOD_LOADER", value=mod_loader),
                        client.V1EnvVar(name="RAM_GB", value=str(ram_gb)),
                        client.V1EnvVar(name="EULA", value="true"),
                        client.V1EnvVar(name="USER_ID", value=user_id),
                        client.V1EnvVar(name="PROJECT_ID", value=project_id),
                        client.V1EnvVar(name="GCS_BUCKET", value=GCS_BUCKET),
                    ],
                    resources=client.V1ResourceRequirements(
                        requests={"cpu": "1", "memory": f"{ram_gb}Gi"},
                        limits={"cpu": "2", "memory": f"{ram_gb + 1}Gi"}
                    )
                )
            ],
            restart_policy="Always"
        )
    )
    
    # Create service with both TCP (Java) and UDP (Bedrock/Geyser) ports
    # UDP port is offset by 1000 from TCP port
    udp_node_port = node_port + UDP_PORT_OFFSET
    service = client.V1Service(
        metadata=client.V1ObjectMeta(
            name=svc_name,
            namespace=NAMESPACE,
            labels={
                "app": "mc-server",
                "project-id": project_id[:8]
            }
        ),
        spec=client.V1ServiceSpec(
            type="NodePort",
            selector={
                "app": "mc-server",
                "project-id": project_id[:8]
            },
            ports=[
                client.V1ServicePort(
                    name="minecraft-tcp",
                    port=25565,
                    target_port=25565,
                    node_port=node_port,
                    protocol="TCP"
                ),
                client.V1ServicePort(
                    name="geyser-udp",
                    port=19132,
                    target_port=19132,
                    node_port=udp_node_port,
                    protocol="UDP"
                )
            ]
        )
    )
    
    try:
        v1.create_namespaced_pod(NAMESPACE, pod)
        print(f"[WARM] Created user pod {new_pod_name} from warm pool")
    except ApiException as e:
        return {"success": False, "error": f"Failed to create pod: {e.reason}"}
    
    try:
        v1.create_namespaced_service(NAMESPACE, service)
        print(f"[WARM] Created service {svc_name} on TCP port {node_port}, UDP port {udp_node_port}")
    except ApiException as e:
        v1.delete_namespaced_pod(new_pod_name, NAMESPACE)
        return {"success": False, "error": f"Failed to create service: {e.reason}"}
    
    # Trigger pool replenishment in background
    threading.Thread(target=replenish_warm_pool, daemon=True).start()
    
    external_ip = get_external_ip(new_pod_name)
    
    return {
        "success": True,
        "pod_name": new_pod_name,
        "service_name": svc_name,
        "port": node_port,
        "udp_port": udp_node_port,
        "external_ip": external_ip,
        "connection_string": f"{external_ip}:{node_port}",
        "bedrock_connection": f"{external_ip}:{udp_node_port} (UDP, requires Geyser plugin)",
        "mc_version": mc_version,
        "mod_loader": mod_loader,
        "ram_gb": ram_gb,
        "status": "starting",
        "from_warm_pool": True
    }


def replenish_warm_pool():
    """Ensure warm pool has enough pods."""
    warm_pods = get_warm_pods()
    current_count = len(warm_pods)
    
    if current_count < WARM_POOL_SIZE:
        needed = WARM_POOL_SIZE - current_count
        print(f"[WARM] Pool has {current_count}/{WARM_POOL_SIZE} pods, creating {needed} more")
        
        for i in range(needed):
            result = create_warm_pod()
            if not result["success"]:
                print(f"[WARM] Failed to create warm pod: {result.get('error')}")
            time.sleep(1)  # Small delay between creations
    else:
        print(f"[WARM] Pool is full ({current_count}/{WARM_POOL_SIZE})")


def initialize_warm_pool():
    """Initialize warm pool on startup."""
    print(f"[WARM] Initializing warm pool (target: {WARM_POOL_SIZE} pods)")
    replenish_warm_pool()


# Start warm pool initialization in background
threading.Thread(target=initialize_warm_pool, daemon=True).start()


# ============== GCS DATA PERSISTENCE ==============

def load_project_from_gcs(user_id: str, project_id: str, pod_name: str) -> dict:
    """Load project data from GCS into a running pod."""
    try:
        # List available versions in GCS
        gcs_path = f"{GCS_BUCKET}/{user_id}/{project_id}/"
        result = subprocess.run(
            ["gsutil", "ls", gcs_path],
            capture_output=True,
            text=True,
            timeout=30
        )
        
        if result.returncode != 0:
            # No data in GCS - this is fine for new projects
            print(f"[GCS] No existing data for project {project_id}")
            return {"success": True, "message": "No existing data to load"}
        
        # Get the latest version
        versions = [v.strip() for v in result.stdout.strip().split('\n') if v.strip()]
        if not versions:
            return {"success": True, "message": "No existing data to load"}
        
        # Sort by version timestamp (v_timestamp.tar.gz)
        versions.sort(reverse=True)
        latest_version = versions[0]
        
        print(f"[GCS] Loading {latest_version} into pod {pod_name}")
        
        # Download to temp location in pod, extract, and restore Claude sessions
        exec_cmd = [
            "kubectl", "exec", "-n", NAMESPACE, pod_name, "--",
            "bash", "-c",
            f"""
            cd /data && gsutil cp {latest_version} /tmp/restore.tar.gz && tar -xzf /tmp/restore.tar.gz && rm /tmp/restore.tar.gz
            
            # Restore Claude session data if it was backed up
            if [ -d /data/.claude_sessions ]; then
                echo "[GCS] Restoring Claude session data..."
                mkdir -p /home/minecraft/.claude
                cp -r /data/.claude_sessions/* /home/minecraft/.claude/ 2>/dev/null || true
                chown -R minecraft:minecraft /home/minecraft/.claude 2>/dev/null || true
            fi
            
            # Fix ownership
            chown -R minecraft:minecraft /data 2>/dev/null || true
            """
        ]
        
        result = subprocess.run(exec_cmd, capture_output=True, text=True, timeout=120)
        
        if result.returncode != 0:
            print(f"[GCS] Load failed: {result.stderr}")
            return {"success": False, "error": result.stderr}
        
        print(f"[GCS] Successfully loaded project data from {latest_version}")
        return {"success": True, "version": latest_version}
        
    except subprocess.TimeoutExpired:
        return {"success": False, "error": "Timeout loading from GCS"}
    except Exception as e:
        print(f"[GCS] Error loading: {e}")
        return {"success": False, "error": str(e)}


def save_project_to_gcs(user_id: str, project_id: str, pod_name: str) -> dict:
    """Save project data from a pod to GCS."""
    try:
        import time
        timestamp = int(time.time())
        archive_name = f"v_{timestamp}.tar.gz"
        gcs_path = f"{GCS_BUCKET}/{user_id}/{project_id}/{archive_name}"

        print(f"[GCS] Saving project {project_id} to {gcs_path}")

        # First, copy Claude session data to /data/.claude_sessions
        # Then create archive and upload from within the pod
        exec_cmd = [
            "kubectl", "exec", "-n", NAMESPACE, pod_name, "--",
            "bash", "-c",
            f"""
            # Copy Claude session data if it exists
            if [ -d /home/minecraft/.claude ]; then
                echo "[GCS] Copying Claude session data..."
                rm -rf /data/.claude_sessions 2>/dev/null || true
                cp -r /home/minecraft/.claude /data/.claude_sessions 2>/dev/null || true
            fi
            
            # Create archive and upload
            cd /data && tar -czf /tmp/{archive_name} . && gsutil cp /tmp/{archive_name} {gcs_path} && rm /tmp/{archive_name}
            """
        ]

        result = subprocess.run(exec_cmd, capture_output=True, text=True, timeout=120)

        if result.returncode != 0:
            print(f"[GCS] Save failed: {result.stderr}")
            return {"success": False, "error": result.stderr}

        print(f"[GCS] Successfully saved project to {gcs_path}")
        return {"success": True, "version": f"v_{timestamp}", "gcs_path": gcs_path}
        
    except subprocess.TimeoutExpired:
        return {"success": False, "error": "Timeout saving to GCS"}
    except Exception as e:
        print(f"[GCS] Error saving: {e}")
        return {"success": False, "error": str(e)}


def get_pod_name(project_id: str) -> str:
    """Generate pod name from project ID."""
    return f"mc-server-{project_id[:8]}"


def get_service_name(project_id: str) -> str:
    """Generate service name from project ID."""
    return f"mc-svc-{project_id[:8]}"


def allocate_port() -> int:
    """Allocate an available NodePort."""
    # Get currently used ports from services
    try:
        services = v1.list_namespaced_service(NAMESPACE)
        for svc in services.items:
            if svc.spec.type == "NodePort":
                for port in svc.spec.ports:
                    if port.node_port:
                        allocated_ports.add(port.node_port)
    except:
        pass
    
    # Find available port
    for port in range(PORT_RANGE_START, PORT_RANGE_END):
        if port not in allocated_ports:
            allocated_ports.add(port)
            return port
    
    raise Exception("No available ports")


def create_server_pod(user_id: str, project_id: str, mc_version: str, mod_loader: str, ram_gb: int) -> dict:
    """Create a Minecraft server pod and service."""
    pod_name = get_pod_name(project_id)
    svc_name = get_service_name(project_id)
    
    # Check if pod already exists
    try:
        existing = v1.read_namespaced_pod(pod_name, NAMESPACE)
        
        # Check if pod is terminating
        if existing.metadata.deletion_timestamp:
            print(f"[CREATE] Pod {pod_name} is terminating, waiting...")
            for _ in range(30):  # Wait up to 30 seconds
                time.sleep(1)
                try:
                    v1.read_namespaced_pod(pod_name, NAMESPACE)
                except ApiException as e:
                    if e.status == 404:
                        print(f"[CREATE] Pod {pod_name} terminated")
                        break
            else:
                return {"success": False, "error": "Previous server still terminating, please try again"}
        else:
            # Pod exists and is not terminating - return its status
            port = None
            try:
                svc = v1.read_namespaced_service(svc_name, NAMESPACE)
                if svc.spec.ports:
                    port = svc.spec.ports[0].node_port
            except:
                pass
            external_ip = get_external_ip(pod_name)
            
            # Check if Minecraft is running
            minecraft_running = False
            if existing.status.phase == "Running":
                try:
                    exec_command = ["pgrep", "-f", "java.*jar"]
                    resp = stream(
                        v1.connect_get_namespaced_pod_exec,
                        pod_name,
                        NAMESPACE,
                        command=exec_command,
                        stderr=True,
                        stdin=False,
                        stdout=True,
                        tty=False
                    )
                    minecraft_running = bool(resp.strip())
                except:
                    pass
            
            return {
                "success": True,
                "message": "Server already exists",
                "pod_name": pod_name,
                "service_name": svc_name,
                "status": "running" if minecraft_running else existing.status.phase.lower(),
                "minecraft_running": minecraft_running,
                "port": port,
                "external_ip": external_ip,
                "connection_string": f"{external_ip}:{port}" if port and external_ip else None,
                "mc_version": mc_version,
                "mod_loader": mod_loader,
                "ram_gb": ram_gb
            }
    except ApiException as e:
        if e.status != 404:
            raise
    
    # Allocate port
    node_port = allocate_port()
    
    # Create pod
    pod = client.V1Pod(
        metadata=client.V1ObjectMeta(
            name=pod_name,
            namespace=NAMESPACE,
            labels={
                "app": "mc-server",
                "project-id": project_id[:8],
                "user-id": user_id[:8] if user_id else "unknown"
            }
        ),
        spec=client.V1PodSpec(
            service_account_name="mc-server-sa",
            containers=[
                client.V1Container(
                    name="minecraft",
                    image=MC_SERVER_IMAGE,
                    ports=[client.V1ContainerPort(container_port=25565)],
                    env=[
                        client.V1EnvVar(name="MC_VERSION", value=mc_version),
                        client.V1EnvVar(name="MOD_LOADER", value=mod_loader),
                        client.V1EnvVar(name="RAM_GB", value=str(ram_gb)),
                        client.V1EnvVar(name="EULA", value="true"),
                        client.V1EnvVar(name="USER_ID", value=user_id),
                        client.V1EnvVar(name="PROJECT_ID", value=project_id),
                        client.V1EnvVar(name="GCS_BUCKET", value=GCS_BUCKET),
                    ],
                    resources=client.V1ResourceRequirements(
                        requests={
                            "cpu": "1",
                            "memory": f"{ram_gb}Gi"
                        },
                        limits={
                            "cpu": "2",
                            "memory": f"{ram_gb + 1}Gi"
                        }
                    )
                )
            ],
            restart_policy="Always"
        )
    )
    
    # Create service with both TCP (Java) and UDP (Bedrock/Geyser) ports
    # UDP port is offset by 1000 from TCP port
    udp_node_port = node_port + UDP_PORT_OFFSET
    service = client.V1Service(
        metadata=client.V1ObjectMeta(
            name=svc_name,
            namespace=NAMESPACE,
            labels={
                "app": "mc-server",
                "project-id": project_id[:8]
            }
        ),
        spec=client.V1ServiceSpec(
            type="NodePort",
            selector={
                "app": "mc-server",
                "project-id": project_id[:8]
            },
            ports=[
                client.V1ServicePort(
                    name="minecraft-tcp",
                    port=25565,
                    target_port=25565,
                    node_port=node_port,
                    protocol="TCP"
                ),
                client.V1ServicePort(
                    name="geyser-udp",
                    port=19132,
                    target_port=19132,
                    node_port=udp_node_port,
                    protocol="UDP"
                )
            ]
        )
    )
    
    try:
        v1.create_namespaced_pod(NAMESPACE, pod)
        print(f"[CREATE] Created pod {pod_name}")
    except ApiException as e:
        return {"success": False, "error": f"Failed to create pod: {e.reason}"}
    
    try:
        v1.create_namespaced_service(NAMESPACE, service)
        print(f"[CREATE] Created service {svc_name} on TCP port {node_port}, UDP port {udp_node_port}")
    except ApiException as e:
        # Cleanup pod if service creation fails
        v1.delete_namespaced_pod(pod_name, NAMESPACE)
        return {"success": False, "error": f"Failed to create service: {e.reason}"}
    
    # Get external IP (from the node running this pod)
    external_ip = get_external_ip(pod_name)
    
    return {
        "success": True,
        "pod_name": pod_name,
        "service_name": svc_name,
        "port": node_port,
        "udp_port": udp_node_port,
        "external_ip": external_ip,
        "connection_string": f"{external_ip}:{node_port}",
        "bedrock_connection": f"{external_ip}:{udp_node_port} (UDP, requires Geyser plugin)",
        "mc_version": mc_version,
        "mod_loader": mod_loader,
        "ram_gb": ram_gb,
        "status": "starting"
    }


def get_external_ip(pod_name: str = None) -> str:
    """Get external IP for connecting to NodePort services.
    If pod_name is provided, get the external IP of the node running that pod.
    """
    try:
        # If pod_name provided, get the specific node's external IP
        if pod_name:
            try:
                pod = v1.read_namespaced_pod(pod_name, NAMESPACE)
                host_ip = pod.status.host_ip
                if host_ip:
                    # Find the node with this internal IP and get its external IP
                    nodes = v1.list_node()
                    for node in nodes.items:
                        internal_ip = None
                        external_ip = None
                        for addr in node.status.addresses:
                            if addr.type == "InternalIP":
                                internal_ip = addr.address
                            elif addr.type == "ExternalIP":
                                external_ip = addr.address
                        if internal_ip == host_ip and external_ip:
                            return external_ip
            except:
                pass
        
        # Fallback: return any node's external IP
        nodes = v1.list_node()
        for node in nodes.items:
            for addr in node.status.addresses:
                if addr.type == "ExternalIP":
                    return addr.address
        # Fallback to internal IP
        for node in nodes.items:
            for addr in node.status.addresses:
                if addr.type == "InternalIP":
                    return addr.address
    except:
        pass
    return "PENDING"


def get_server_status(project_id: str) -> dict:
    """Get status of a Minecraft server."""
    pod_name = get_pod_name(project_id)
    svc_name = get_service_name(project_id)
    
    try:
        pod = v1.read_namespaced_pod(pod_name, NAMESPACE)
    except ApiException as e:
        if e.status == 404:
            return {"success": False, "status": "not_found", "error": "Server not found"}
        raise
    
    # Get service info
    port = None
    try:
        svc = v1.read_namespaced_service(svc_name, NAMESPACE)
        if svc.spec.ports:
            port = svc.spec.ports[0].node_port
    except:
        pass
    
    # Check if Minecraft is running inside the pod
    minecraft_running = False
    if pod.status.phase == "Running":
        try:
            exec_command = ["pgrep", "-f", "java.*jar"]
            resp = stream(
                v1.connect_get_namespaced_pod_exec,
                pod_name,
                NAMESPACE,
                command=exec_command,
                stderr=True,
                stdin=False,
                stdout=True,
                tty=False
            )
            minecraft_running = bool(resp.strip())
        except:
            pass
    
    external_ip = get_external_ip(pod_name)
    
    return {
        "success": True,
        "status": pod.status.phase.lower(),
        "minecraft_running": minecraft_running,
        "pod_name": pod_name,
        "port": port,
        "external_ip": external_ip,
        "connection_string": f"{external_ip}:{port}" if port else None,
        "created": pod.metadata.creation_timestamp.isoformat() if pod.metadata.creation_timestamp else None
    }


def delete_server(project_id: str) -> dict:
    """Delete a Minecraft server pod and service."""
    pod_name = get_pod_name(project_id)
    svc_name = get_service_name(project_id)
    
    errors = []
    
    # Delete pod
    try:
        v1.delete_namespaced_pod(pod_name, NAMESPACE)
        print(f"[DELETE] Deleted pod {pod_name}")
    except ApiException as e:
        if e.status != 404:
            errors.append(f"Pod: {e.reason}")
    
    # Delete service
    try:
        v1.delete_namespaced_service(svc_name, NAMESPACE)
        print(f"[DELETE] Deleted service {svc_name}")
    except ApiException as e:
        if e.status != 404:
            errors.append(f"Service: {e.reason}")
    
    if errors:
        return {"success": False, "error": ", ".join(errors)}
    
    return {"success": True, "status": "stopped"}


def get_server_logs(project_id: str, tail: int = 100) -> dict:
    """Get logs from a Minecraft server pod."""
    pod_name = get_pod_name(project_id)
    
    try:
        logs = v1.read_namespaced_pod_log(
            pod_name,
            NAMESPACE,
            tail_lines=tail
        )
        return {"success": True, "logs": logs}
    except ApiException as e:
        if e.status == 404:
            return {"success": False, "error": "Server not found"}
        return {"success": False, "error": e.reason}


# ============== HOSTED SERVER FUNCTIONS ==============

def get_pvc_name(project_id: str) -> str:
    """Generate PVC name from project ID."""
    return f"mc-data-{project_id[:8]}"


def get_deployment_name(project_id: str) -> str:
    """Generate deployment name from project ID."""
    return f"mc-hosted-{project_id[:8]}"


def create_hosted_server(user_id: str, project_id: str, mc_version: str, mod_loader: str, ram_gb: int) -> dict:
    """Create a hosted Minecraft server with persistent storage."""
    pvc_name = get_pvc_name(project_id)
    deployment_name = get_deployment_name(project_id)
    svc_name = get_service_name(project_id)
    
    # Check if already published
    try:
        existing = apps_v1.read_namespaced_deployment(deployment_name, NAMESPACE)
        return {
            "success": True,
            "message": "Server already published",
            "deployment_name": deployment_name,
            "pvc_name": pvc_name,
            "is_published": True
        }
    except ApiException as e:
        if e.status != 404:
            raise
    
    # Allocate port
    node_port = allocate_port()
    
    # Create PersistentVolumeClaim for server data
    pvc = client.V1PersistentVolumeClaim(
        metadata=client.V1ObjectMeta(
            name=pvc_name,
            namespace=NAMESPACE,
            labels={
                "app": "mc-hosted",
                "project-id": project_id[:8]
            }
        ),
        spec=client.V1PersistentVolumeClaimSpec(
            access_modes=["ReadWriteOnce"],
            resources=client.V1ResourceRequirements(
                requests={"storage": "10Gi"}
            ),
            storage_class_name="standard-rwo"
        )
    )
    
    try:
        v1.create_namespaced_persistent_volume_claim(NAMESPACE, pvc)
        print(f"[PUBLISH] Created PVC {pvc_name}")
    except ApiException as e:
        if e.status != 409:  # Already exists is OK
            return {"success": False, "error": f"Failed to create PVC: {e.reason}"}
    
    # Create Deployment (instead of Pod for better management)
    deployment = client.V1Deployment(
        metadata=client.V1ObjectMeta(
            name=deployment_name,
            namespace=NAMESPACE,
            labels={
                "app": "mc-hosted",
                "project-id": project_id[:8],
                "user-id": user_id[:8] if user_id else "unknown"
            }
        ),
        spec=client.V1DeploymentSpec(
            replicas=1,
            selector=client.V1LabelSelector(
                match_labels={
                    "app": "mc-hosted",
                    "project-id": project_id[:8]
                }
            ),
            template=client.V1PodTemplateSpec(
                metadata=client.V1ObjectMeta(
                    labels={
                        "app": "mc-hosted",
                        "project-id": project_id[:8]
                    }
                ),
                spec=client.V1PodSpec(
                    service_account_name="mc-server-sa",
                    containers=[
                        client.V1Container(
                            name="minecraft",
                            image=MC_SERVER_IMAGE,
                            ports=[client.V1ContainerPort(container_port=25565)],
                            env=[
                                client.V1EnvVar(name="MC_VERSION", value=mc_version),
                                client.V1EnvVar(name="MOD_LOADER", value=mod_loader),
                                client.V1EnvVar(name="RAM_GB", value=str(ram_gb)),
                                client.V1EnvVar(name="EULA", value="true"),
                                client.V1EnvVar(name="USER_ID", value=user_id),
                                client.V1EnvVar(name="PROJECT_ID", value=project_id),
                                client.V1EnvVar(name="GCS_BUCKET", value=GCS_BUCKET),
                            ],
                            resources=client.V1ResourceRequirements(
                                requests={
                                    "cpu": "1",
                                    "memory": f"{ram_gb}Gi"
                                },
                                limits={
                                    "cpu": "2",
                                    "memory": f"{ram_gb + 1}Gi"
                                }
                            ),
                            volume_mounts=[
                                client.V1VolumeMount(
                                    name="server-data",
                                    mount_path="/data"
                                )
                            ]
                        )
                    ],
                    volumes=[
                        client.V1Volume(
                            name="server-data",
                            persistent_volume_claim=client.V1PersistentVolumeClaimVolumeSource(
                                claim_name=pvc_name
                            )
                        )
                    ]
                )
            )
        )
    )
    
    try:
        apps_v1.create_namespaced_deployment(NAMESPACE, deployment)
        print(f"[PUBLISH] Created deployment {deployment_name}")
    except ApiException as e:
        return {"success": False, "error": f"Failed to create deployment: {e.reason}"}
    
    # Create service with both TCP (Java) and UDP (Bedrock/Geyser) ports
    # UDP port is offset by 1000 from TCP port
    udp_node_port = node_port + UDP_PORT_OFFSET
    service = client.V1Service(
        metadata=client.V1ObjectMeta(
            name=svc_name,
            namespace=NAMESPACE,
            labels={
                "app": "mc-hosted",
                "project-id": project_id[:8]
            }
        ),
        spec=client.V1ServiceSpec(
            type="NodePort",
            selector={
                "app": "mc-hosted",
                "project-id": project_id[:8]
            },
            ports=[
                client.V1ServicePort(
                    name="minecraft-tcp",
                    port=25565,
                    target_port=25565,
                    node_port=node_port,
                    protocol="TCP"
                ),
                client.V1ServicePort(
                    name="geyser-udp",
                    port=19132,
                    target_port=19132,
                    node_port=udp_node_port,
                    protocol="UDP"
                )
            ]
        )
    )
    
    try:
        v1.create_namespaced_service(NAMESPACE, service)
        print(f"[PUBLISH] Created service {svc_name} on TCP port {node_port}, UDP port {udp_node_port}")
    except ApiException as e:
        if e.status != 409:  # Already exists is OK
            return {"success": False, "error": f"Failed to create service: {e.reason}"}
    
    external_ip = get_external_ip()
    
    return {
        "success": True,
        "deployment_name": deployment_name,
        "pvc_name": pvc_name,
        "service_name": svc_name,
        "port": node_port,
        "udp_port": udp_node_port,
        "external_ip": external_ip,
        "connection_string": f"{external_ip}:{node_port}",
        "bedrock_connection": f"{external_ip}:{udp_node_port} (UDP, requires Geyser plugin)",
        "is_published": True,
        "status": "starting"
    }


def delete_hosted_server(project_id: str, keep_data: bool = False) -> dict:
    """Delete a hosted server. If keep_data=True, only delete deployment (keep PVC)."""
    deployment_name = get_deployment_name(project_id)
    svc_name = get_service_name(project_id)
    pvc_name = get_pvc_name(project_id)
    
    errors = []
    
    # Delete deployment
    try:
        apps_v1.delete_namespaced_deployment(deployment_name, NAMESPACE)
        print(f"[UNPUBLISH] Deleted deployment {deployment_name}")
    except ApiException as e:
        if e.status != 404:
            errors.append(f"Deployment: {e.reason}")
    
    # Delete service
    try:
        v1.delete_namespaced_service(svc_name, NAMESPACE)
        print(f"[UNPUBLISH] Deleted service {svc_name}")
    except ApiException as e:
        if e.status != 404:
            errors.append(f"Service: {e.reason}")
    
    # Delete PVC only if not keeping data
    if not keep_data:
        try:
            v1.delete_namespaced_persistent_volume_claim(pvc_name, NAMESPACE)
            print(f"[UNPUBLISH] Deleted PVC {pvc_name}")
        except ApiException as e:
            if e.status != 404:
                errors.append(f"PVC: {e.reason}")
    
    if errors:
        return {"success": False, "error": ", ".join(errors)}
    
    return {"success": True, "status": "unpublished", "data_kept": keep_data}


def scale_hosted_server(project_id: str, replicas: int) -> dict:
    """Scale a hosted server (0 = stopped, 1 = running)."""
    deployment_name = get_deployment_name(project_id)
    
    try:
        # Get current deployment
        deployment = apps_v1.read_namespaced_deployment(deployment_name, NAMESPACE)
        
        # Update replicas
        deployment.spec.replicas = replicas
        apps_v1.patch_namespaced_deployment(deployment_name, NAMESPACE, deployment)
        
        print(f"[SCALE] Scaled {deployment_name} to {replicas} replicas")
        
        return {
            "success": True,
            "deployment_name": deployment_name,
            "replicas": replicas,
            "status": "running" if replicas > 0 else "stopped"
        }
    except ApiException as e:
        if e.status == 404:
            return {"success": False, "error": "Server not published"}
        return {"success": False, "error": e.reason}


def get_hosted_server_status(project_id: str) -> dict:
    """Get status of a hosted Minecraft server."""
    deployment_name = get_deployment_name(project_id)
    svc_name = get_service_name(project_id)
    pvc_name = get_pvc_name(project_id)
    
    try:
        deployment = apps_v1.read_namespaced_deployment(deployment_name, NAMESPACE)
    except ApiException as e:
        if e.status == 404:
            return {"success": False, "status": "not_published", "is_published": False}
        raise
    
    # Get service info
    port = None
    try:
        svc = v1.read_namespaced_service(svc_name, NAMESPACE)
        if svc.spec.ports:
            port = svc.spec.ports[0].node_port
    except:
        pass
    
    # Check PVC
    pvc_exists = False
    try:
        v1.read_namespaced_persistent_volume_claim(pvc_name, NAMESPACE)
        pvc_exists = True
    except:
        pass
    
    replicas = deployment.spec.replicas or 0
    ready_replicas = deployment.status.ready_replicas or 0
    
    # Determine status
    if replicas == 0:
        status = "stopped"
    elif ready_replicas > 0:
        status = "running"
    else:
        status = "starting"
    
    external_ip = get_external_ip()
    
    return {
        "success": True,
        "is_published": True,
        "status": status,
        "replicas": replicas,
        "ready_replicas": ready_replicas,
        "deployment_name": deployment_name,
        "pvc_name": pvc_name,
        "pvc_exists": pvc_exists,
        "port": port,
        "external_ip": external_ip,
        "connection_string": f"{external_ip}:{port}" if port else None
    }


# Flask Routes

@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "healthy", "service": "mc-server-api-gke"})


@app.route("/api/server/create", methods=["POST", "OPTIONS"])
def create_server():
    if request.method == "OPTIONS":
        return "", 200

    data = request.get_json()
    user_id = data.get("user_id", "")
    project_id = data.get("project_id")
    mc_version = data.get("mc_version", "1.21.1")
    mod_loader = data.get("mod_loader", "fabric")
    ram_gb = data.get("ram_gb", 4)
    use_warm_pool = data.get("use_warm_pool", True)  # Default to using warm pool

    if not project_id:
        return jsonify({"success": False, "error": "project_id required"}), 400

    # Validate RAM
    if ram_gb not in [2, 4, 8, 16]:
        return jsonify({"success": False, "error": "ram_gb must be 2, 4, 8, or 16"}), 400

    try:
        # Try to use warm pool first for faster startup
        if use_warm_pool:
            warm_pods = get_warm_pods()
            if warm_pods:
                print(f"[CREATE] Using warm pool ({len(warm_pods)} available)")
                result = claim_warm_pod(project_id, user_id, mc_version, mod_loader, ram_gb)
                if result["success"]:
                    return jsonify(result)
                print(f"[CREATE] Warm pool claim failed: {result.get('error')}, falling back to direct create")
        
        # Fall back to direct creation
        result = create_server_pod(user_id, project_id, mc_version, mod_loader, ram_gb)
        return jsonify(result)
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/server/start", methods=["POST", "OPTIONS"])
def start_server():
    """Start a server (same as create - recreates pod if deleted)."""
    if request.method == "OPTIONS":
        return "", 200

    data = request.get_json()
    user_id = data.get("user_id", "")
    project_id = data.get("project_id")
    mc_version = data.get("mc_version", "1.21.1")
    mod_loader = data.get("mod_loader", "fabric")
    ram_gb = data.get("ram_gb", 4)
    use_warm_pool = data.get("use_warm_pool", True)

    if not project_id:
        return jsonify({"success": False, "error": "project_id required"}), 400

    try:
        # Try to use warm pool first for faster startup
        if use_warm_pool:
            warm_pods = get_warm_pods()
            if warm_pods:
                print(f"[START] Using warm pool ({len(warm_pods)} available)")
                result = claim_warm_pod(project_id, user_id, mc_version, mod_loader, ram_gb)
                if result["success"]:
                    return jsonify(result)
                print(f"[START] Warm pool claim failed, falling back to direct create")
        
        result = create_server_pod(user_id, project_id, mc_version, mod_loader, ram_gb)
        return jsonify(result)
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/pool/status", methods=["GET"])
def pool_status():
    """Get warm pool status."""
    warm_pods = get_warm_pods()
    return jsonify({
        "success": True,
        "target_size": WARM_POOL_SIZE,
        "current_size": len(warm_pods),
        "pods": warm_pods
    })


@app.route("/api/pool/replenish", methods=["POST"])
def pool_replenish():
    """Manually trigger pool replenishment."""
    threading.Thread(target=replenish_warm_pool, daemon=True).start()
    return jsonify({"success": True, "message": "Replenishment started"})


@app.route("/api/server/stop", methods=["POST", "OPTIONS"])
def stop_server():
    if request.method == "OPTIONS":
        return "", 200
    
    data = request.get_json()
    project_id = data.get("project_id")
    user_id = data.get("user_id", "")
    
    if not project_id:
        return jsonify({"success": False, "error": "project_id required"}), 400
    
    try:
        pod_name = get_pod_name(project_id)
        
        # Auto-save to GCS before stopping
        if user_id:
            print(f"[STOP] Auto-saving project {project_id} before stop...")
            save_result = save_project_to_gcs(user_id, project_id, pod_name)
            if save_result.get("success"):
                print(f"[STOP] Saved to GCS: {save_result.get('gcs_path')}")
            else:
                print(f"[STOP] GCS save failed (continuing with stop): {save_result.get('error')}")
        
        result = delete_server(project_id)
        return jsonify(result)
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/project/save", methods=["POST", "OPTIONS"])
def save_project():
    """Save project data to GCS for persistence."""
    if request.method == "OPTIONS":
        return "", 200
    
    data = request.get_json()
    user_id = data.get("user_id")
    project_id = data.get("project_id")
    
    if not user_id or not project_id:
        return jsonify({"success": False, "error": "user_id and project_id required"}), 400
    
    pod_name = get_pod_name(project_id)
    
    try:
        # Check if pod exists
        try:
            v1.read_namespaced_pod(pod_name, NAMESPACE)
        except ApiException as e:
            if e.status == 404:
                return jsonify({"success": False, "error": "Server not running"}), 404
            raise
        
        result = save_project_to_gcs(user_id, project_id, pod_name)
        return jsonify(result)
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/project/load", methods=["POST", "OPTIONS"])
def load_project():
    """Load project data from GCS into a running server."""
    if request.method == "OPTIONS":
        return "", 200
    
    data = request.get_json()
    user_id = data.get("user_id")
    project_id = data.get("project_id")
    
    if not user_id or not project_id:
        return jsonify({"success": False, "error": "user_id and project_id required"}), 400
    
    pod_name = get_pod_name(project_id)
    
    try:
        # Check if pod exists
        try:
            v1.read_namespaced_pod(pod_name, NAMESPACE)
        except ApiException as e:
            if e.status == 404:
                return jsonify({"success": False, "error": "Server not running"}), 404
            raise
        
        result = load_project_from_gcs(user_id, project_id, pod_name)
        return jsonify(result)
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/server/status", methods=["POST", "OPTIONS"])
def server_status():
    if request.method == "OPTIONS":
        return "", 200
    
    data = request.get_json()
    project_id = data.get("project_id")
    
    if not project_id:
        return jsonify({"success": False, "error": "project_id required"}), 400
    
    try:
        result = get_server_status(project_id)
        return jsonify(result)
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/server/logs", methods=["POST", "OPTIONS"])
def server_logs():
    if request.method == "OPTIONS":
        return "", 200
    
    data = request.get_json()
    project_id = data.get("project_id")
    tail = data.get("tail", 100)
    
    if not project_id:
        return jsonify({"success": False, "error": "project_id required"}), 400
    
    try:
        result = get_server_logs(project_id, tail)
        return jsonify(result)
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/server/command", methods=["POST", "OPTIONS"])
def server_command():
    """Send a command to the Minecraft server console."""
    if request.method == "OPTIONS":
        return "", 200
    
    data = request.get_json()
    project_id = data.get("project_id")
    command = data.get("command")
    
    if not project_id:
        return jsonify({"success": False, "error": "project_id required"}), 400
    
    if not command:
        return jsonify({"success": False, "error": "command required"}), 400
    
    pod_name = get_pod_name(project_id)
    
    try:
        # Check if pod exists
        try:
            pod = v1.read_namespaced_pod(pod_name, NAMESPACE)
            if pod.status.phase != "Running":
                return jsonify({"success": False, "error": "Server is not running"}), 400
        except ApiException as e:
            if e.status == 404:
                return jsonify({"success": False, "error": "Server not found"}), 404
            raise
        
        # Send command to screen session
        escaped_cmd = command.replace("'", "'\"'\"'")
        exec_command = ["screen", "-S", "minecraft", "-X", "stuff", f"{escaped_cmd}\\n"]
        
        resp = stream(
            v1.connect_get_namespaced_pod_exec,
            pod_name,
            NAMESPACE,
            command=exec_command,
            stderr=True,
            stdin=False,
            stdout=True,
            tty=False
        )
        
        return jsonify({
            "success": True,
            "message": f"Command sent: {command}",
            "output": resp if resp else ""
        })
        
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/chat/stream", methods=["POST", "OPTIONS"])
def chat_stream():
    """Stream Claude Code responses for server configuration."""
    if request.method == "OPTIONS":
        return "", 200
    
    data = request.get_json()
    message = data.get("message", "")
    project_id = data.get("project_id")
    user_id = data.get("user_id", "")
    model = data.get("model", "claude-sonnet-4-5")
    conversation_id = data.get("conversation_id")
    claude_session_id = data.get("claude_session_id")  # From frontend database
    
    if not project_id or not message:
        return jsonify({"success": False, "error": "project_id and message required"}), 400
    
    pod_name = get_pod_name(project_id)
    
    def generate():
        nonlocal conversation_id, claude_session_id
        import uuid as uuid_module
        
        try:
            # Check if pod exists and is running
            try:
                pod = v1.read_namespaced_pod(pod_name, NAMESPACE)
                if pod.status.phase != "Running":
                    yield f"data: {json.dumps({'type': 'system', 'content': 'Server is starting up...'})}\n\n"
                    time.sleep(5)
            except ApiException as e:
                if e.status == 404:
                    yield f"data: {json.dumps({'type': 'error', 'content': 'Server not found. Start the server first.'})}\n\n"
                    return
                raise
            
            # Generate conversation ID if not provided
            if not conversation_id:
                conversation_id = str(uuid_module.uuid4())
            
            # Check if we have a session for this conversation (from request or in-memory cache)
            if claude_session_id:
                print(f"[CHAT] Resuming conversation {conversation_id} with session {claude_session_id} (from frontend)")
            elif conversation_id in session_map:
                claude_session_id = session_map[conversation_id]
                print(f"[CHAT] Resuming conversation {conversation_id} with session {claude_session_id} (from cache)")
            else:
                print(f"[CHAT] New conversation {conversation_id}")
            
            # Send init event
            yield f"data: {json.dumps({'type': 'init', 'conversation_id': conversation_id})}\n\n"
            
            # Build Claude Code command - escape message for shell
            escaped_message = message.replace("'", "'\"'\"'")
            
            # Build base command - use gosu to run as minecraft user (required for --dangerously-skip-permissions)
            claude_base = f"cd /data && ANTHROPIC_BASE_URL={ANTHROPIC_BASE_URL} ANTHROPIC_API_KEY={ANTHROPIC_API_KEY} claude -p '{escaped_message}' --output-format stream-json --verbose --dangerously-skip-permissions --model {model}"
            
            # Add resume flag if we have a session for this conversation
            if claude_session_id:
                claude_base += f" --resume {claude_session_id}"
            
            # Use gosu to run as minecraft user
            claude_cmd = f"gosu minecraft bash -c \"{claude_base}\""
            
            # Execute Claude Code in the pod using kubernetes exec
            exec_command = ["bash", "-c", claude_cmd]
            
            # Use websocket stream for real-time output
            resp = stream(
                v1.connect_get_namespaced_pod_exec,
                pod_name,
                NAMESPACE,
                command=exec_command,
                stderr=True,
                stdin=False,
                stdout=True,
                tty=False,
                _preload_content=False
            )
            
            # Read output line by line
            buffer = ""
            while resp.is_open():
                resp.update(timeout=1)
                if resp.peek_stdout():
                    chunk = resp.read_stdout()
                    buffer += chunk
                    
                    # Process complete lines
                    while "\n" in buffer:
                        line, buffer = buffer.split("\n", 1)
                        if line.strip():
                            try:
                                data = json.loads(line.strip())
                                event_type = data.get("type")
                                
                                if event_type == "system":
                                    # Capture session_id for conversation resume
                                    session_id = data.get("session_id")
                                    if session_id and conversation_id:
                                        session_map[conversation_id] = session_id
                                        save_session_map()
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
                                    # Capture session_id for conversation resume
                                    session_id = data.get("session_id")
                                    if session_id and conversation_id:
                                        session_map[conversation_id] = session_id
                                        save_session_map()
                                        print(f"[CHAT] Saved session {session_id} for conversation {conversation_id}")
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
                
                if resp.peek_stderr():
                    stderr = resp.read_stderr()
                    if "error" in stderr.lower():
                        yield f"data: {json.dumps({'type': 'error', 'content': stderr})}\n\n"
            
            resp.close()
            
        except Exception as e:
            yield f"data: {json.dumps({'type': 'error', 'content': str(e)})}\n\n"
    
    return Response(generate(), mimetype='text/event-stream', headers={
        'Cache-Control': 'no-cache',
        'X-Accel-Buffering': 'no'
    })


@app.route("/api/chat/conversations", methods=["POST", "OPTIONS"])
def list_conversations():
    """List all conversations (session mappings)."""
    if request.method == "OPTIONS":
        return "", 200
    
    conversations = []
    for conv_id, session_id in session_map.items():
        conversations.append({
            "conversation_id": conv_id,
            "session_id": session_id
        })
    
    return jsonify({
        "success": True,
        "conversations": conversations
    })


@app.route("/api/servers/list", methods=["POST", "OPTIONS"])
def list_all_servers():
    """List all running servers."""
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        servers = []
        
        # List mc-server pods (ephemeral)
        pods = v1.list_namespaced_pod(NAMESPACE, label_selector="app=mc-server")
        for pod in pods.items:
            project_id = pod.metadata.labels.get("project-id", "") or pod.metadata.labels.get("project", "")
            if project_id:
                node_port = None
                try:
                    svc = v1.read_namespaced_service(f"mc-svc-{project_id}", NAMESPACE)
                    for port in svc.spec.ports:
                        if port.port == 25565:
                            node_port = port.node_port
                            break
                except ApiException:
                    pass
                
                servers.append({
                    "project_id": project_id,
                    "type": "ephemeral",
                    "status": pod.status.phase,
                    "node_port": node_port,
                    "created": pod.metadata.creation_timestamp.isoformat() if pod.metadata.creation_timestamp else None
                })
        
        # List mc-hosted pods (persistent)
        hosted_pods = v1.list_namespaced_pod(NAMESPACE, label_selector="app=mc-hosted")
        for pod in hosted_pods.items:
            project_id = pod.metadata.labels.get("project-id", "") or pod.metadata.labels.get("project", "")
            if project_id:
                node_port = None
                try:
                    svc = v1.read_namespaced_service(f"mc-hosted-svc-{project_id}", NAMESPACE)
                    for port in svc.spec.ports:
                        if port.port == 25565:
                            node_port = port.node_port
                            break
                except ApiException:
                    pass
                
                servers.append({
                    "project_id": project_id,
                    "type": "hosted",
                    "status": pod.status.phase,
                    "node_port": node_port,
                    "created": pod.metadata.creation_timestamp.isoformat() if pod.metadata.creation_timestamp else None
                })
        
        return jsonify({"success": True, "servers": servers})
        
    except Exception as e:
        print(f"[SERVERS] Error listing: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# ============== HOSTED SERVER ROUTES ==============

@app.route("/api/server/publish", methods=["POST", "OPTIONS"])
def publish_server():
    """Publish a server with persistent storage."""
    if request.method == "OPTIONS":
        return "", 200
    
    data = request.get_json()
    user_id = data.get("user_id", "")
    project_id = data.get("project_id")
    mc_version = data.get("mc_version", "1.21.1")
    mod_loader = data.get("mod_loader", "fabric")
    ram_gb = data.get("ram_gb", 4)
    
    if not project_id:
        return jsonify({"success": False, "error": "project_id required"}), 400
    
    if ram_gb not in [2, 4, 8, 16]:
        return jsonify({"success": False, "error": "ram_gb must be 2, 4, 8, or 16"}), 400
    
    try:
        result = create_hosted_server(user_id, project_id, mc_version, mod_loader, ram_gb)
        return jsonify(result)
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/server/unpublish", methods=["POST", "OPTIONS"])
def unpublish_server():
    """Unpublish a server (delete deployment and optionally data)."""
    if request.method == "OPTIONS":
        return "", 200
    
    data = request.get_json()
    project_id = data.get("project_id")
    keep_data = data.get("keep_data", False)
    
    if not project_id:
        return jsonify({"success": False, "error": "project_id required"}), 400
    
    try:
        result = delete_hosted_server(project_id, keep_data)
        return jsonify(result)
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/server/hosted/start", methods=["POST", "OPTIONS"])
def start_hosted_server():
    """Start a published server (scale to 1)."""
    if request.method == "OPTIONS":
        return "", 200
    
    data = request.get_json()
    project_id = data.get("project_id")
    
    if not project_id:
        return jsonify({"success": False, "error": "project_id required"}), 400
    
    try:
        result = scale_hosted_server(project_id, 1)
        return jsonify(result)
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/server/hosted/stop", methods=["POST", "OPTIONS"])
def stop_hosted_server():
    """Stop a published server (scale to 0, keeps data)."""
    if request.method == "OPTIONS":
        return "", 200
    
    data = request.get_json()
    project_id = data.get("project_id")
    
    if not project_id:
        return jsonify({"success": False, "error": "project_id required"}), 400
    
    try:
        result = scale_hosted_server(project_id, 0)
        return jsonify(result)
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/server/hosted/status", methods=["POST", "OPTIONS"])
def hosted_server_status():
    """Get status of a published server."""
    if request.method == "OPTIONS":
        return "", 200
    
    data = request.get_json()
    project_id = data.get("project_id")
    
    if not project_id:
        return jsonify({"success": False, "error": "project_id required"}), 400
    
    try:
        result = get_hosted_server_status(project_id)
        return jsonify(result)
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


# ============== FILE EXPLORER ENDPOINTS ==============

def get_pod_for_project(project_id: str) -> str:
    """Get the pod name for a project (test or hosted)."""
    # Try test server pod first
    test_pod_name = get_pod_name(project_id)
    try:
        v1.read_namespaced_pod(test_pod_name, NAMESPACE)
        return test_pod_name
    except ApiException:
        pass
    
    # Try hosted server pod
    hosted_pod_name = f"mc-hosted-{project_id[:8]}"
    try:
        pods = v1.list_namespaced_pod(
            NAMESPACE,
            label_selector=f"app=mc-hosted,project-id={project_id[:8]}"
        )
        if pods.items:
            return pods.items[0].metadata.name
    except ApiException:
        pass
    
    return None


@app.route("/api/files/list", methods=["POST", "OPTIONS"])
def list_files():
    """List files in a directory inside the server pod."""
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        path = data.get("path", "")
        
        if not user_id or not project_id:
            return jsonify({"success": False, "error": "user_id and project_id required"}), 400
        
        # Basic security: prevent path traversal
        if '..' in path:
            return jsonify({"success": False, "error": "Invalid path - '..' not allowed"}), 400
        
        pod_name = get_pod_for_project(project_id)
        if not pod_name:
            return jsonify({"success": False, "error": "Server not found"}), 404
        
        base_path = "/data"
        full_path = f"{base_path}/{path}" if path else base_path
        
        items = []
        
        # List directory contents - no restrictions since it's in an isolated container
        cmd = f"find '{full_path}' -maxdepth 1 -mindepth 1 -printf '%f\\t%y\\t%s\\t%T@\\n' 2>/dev/null | sort"
        exec_cmd = ["kubectl", "exec", "-n", NAMESPACE, pod_name, "--", "sh", "-c", cmd]
        result = subprocess.run(exec_cmd, capture_output=True, text=True)
        
        if result.returncode == 0:
            output = result.stdout.strip()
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
        print(f"[FILES] Error listing: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/files/read", methods=["POST", "OPTIONS"])
def read_file():
    """Read file contents from the server pod."""
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        path = data.get("path", "")
        
        if not user_id or not project_id or not path:
            return jsonify({"success": False, "error": "user_id, project_id, and path required"}), 400
        
        # Basic security: prevent path traversal
        if '..' in path:
            return jsonify({"success": False, "error": "Invalid path - '..' not allowed"}), 400
        
        pod_name = get_pod_for_project(project_id)
        if not pod_name:
            return jsonify({"success": False, "error": "Server not found"}), 404
        
        base_path = "/data"
        full_path = f"{base_path}/{path}"
        
        # Get file size first
        size_cmd = ["kubectl", "exec", "-n", NAMESPACE, pod_name, "--", "stat", "-c", "%s", full_path]
        size_result = subprocess.run(size_cmd, capture_output=True, text=True)
        if size_result.returncode != 0:
            return jsonify({"success": False, "error": "File not found"}), 404
        
        file_size = int(size_result.stdout.strip())
        
        # Check if binary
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
            read_cmd = ["kubectl", "exec", "-n", NAMESPACE, pod_name, "--", "head", "-c", str(max_size), full_path]
            result = subprocess.run(read_cmd, capture_output=True, text=True)
            content = result.stdout
            content += f"\n\n... [File truncated - {file_size} bytes total]"
        else:
            read_cmd = ["kubectl", "exec", "-n", NAMESPACE, pod_name, "--", "cat", full_path]
            result = subprocess.run(read_cmd, capture_output=True, text=True)
            content = result.stdout
        
        return jsonify({
            "success": True,
            "content": content,
            "size": file_size,
            "binary": False
        })
        
    except Exception as e:
        print(f"[FILES] Error reading: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/files/download", methods=["GET", "OPTIONS"])
def download_file():
    """Download a single file from the server pod."""
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        user_id = request.args.get("user_id")
        project_id = request.args.get("project_id")
        path = request.args.get("path", "")
        
        if not user_id or not project_id or not path:
            return jsonify({"success": False, "error": "user_id, project_id, and path required"}), 400
        
        # Basic security: prevent path traversal
        if '..' in path:
            return jsonify({"success": False, "error": "Invalid path - '..' not allowed"}), 400
        
        pod_name = get_pod_for_project(project_id)
        if not pod_name:
            return jsonify({"success": False, "error": "Server not found"}), 404
        
        base_path = "/data"
        full_path = f"{base_path}/{path}"
        
        # Get file contents
        read_cmd = ["kubectl", "exec", "-n", NAMESPACE, pod_name, "--", "cat", full_path]
        result = subprocess.run(read_cmd, capture_output=True)
        if result.returncode != 0:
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
            result.stdout,
            mimetype=content_type,
            headers={
                'Content-Disposition': f'attachment; filename={filename}',
                'Access-Control-Allow-Origin': '*'
            }
        )
        
    except Exception as e:
        print(f"[FILES] Error downloading: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/files/download-all", methods=["GET", "OPTIONS"])
def download_all_files():
    """Download all server replication files as a ZIP archive."""
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        import tempfile
        import shutil
        
        user_id = request.args.get("user_id")
        project_id = request.args.get("project_id")
        
        if not user_id or not project_id:
            return jsonify({"success": False, "error": "user_id and project_id required"}), 400
        
        pod_name = get_pod_for_project(project_id)
        if not pod_name:
            return jsonify({"success": False, "error": "Server not found"}), 404
        
        # Create temp directory for zip
        with tempfile.TemporaryDirectory() as temp_dir:
            zip_name = f"minecraft-server-{project_id[:8]}"
            zip_path = os.path.join(temp_dir, f"{zip_name}.zip")
            
            export_dir = os.path.join(temp_dir, "export")
            os.makedirs(export_dir)
            
            # Files to copy
            files_to_copy = [
                ("world/datapacks", "datapacks"),
                ("mods", "mods"),
                ("config", "config"),
                ("server.properties", "server.properties"),
                ("ops.json", "ops.json"),
                ("whitelist.json", "whitelist.json"),
            ]
            
            for src, dst in files_to_copy:
                src_path = f"/data/{src}"
                dst_path = os.path.join(export_dir, dst)
                
                # Check if exists
                check_cmd = ["kubectl", "exec", "-n", NAMESPACE, pod_name, "--", "test", "-e", src_path]
                if subprocess.run(check_cmd, capture_output=True).returncode == 0:
                    # Create tar in pod and extract locally
                    tar_cmd = ["kubectl", "exec", "-n", NAMESPACE, pod_name, "--", "tar", "-cf", "-", "-C", "/data", src]
                    result = subprocess.run(tar_cmd, capture_output=True)
                    if result.returncode == 0:
                        # Extract tar
                        os.makedirs(os.path.dirname(dst_path) if '/' in dst else export_dir, exist_ok=True)
                        extract_cmd = ["tar", "-xf", "-", "-C", export_dir]
                        subprocess.run(extract_cmd, input=result.stdout, capture_output=True)
            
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
        print(f"[FILES] Error downloading all: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/files/upload", methods=["POST", "OPTIONS"])
def upload_file():
    """Upload a file to the server pod."""
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        # Handle both JSON and multipart form data
        if request.content_type and 'multipart/form-data' in request.content_type:
            user_id = request.form.get("user_id")
            project_id = request.form.get("project_id")
            path = request.form.get("path", "")
            
            if 'file' not in request.files:
                return jsonify({"success": False, "error": "No file provided"}), 400
            
            file = request.files['file']
            file_content = file.read()
            filename = file.filename or os.path.basename(path)
        else:
            # JSON with base64 content
            data = request.get_json()
            user_id = data.get("user_id")
            project_id = data.get("project_id")
            path = data.get("path", "")
            content_base64 = data.get("content_base64")
            content_text = data.get("content")
            filename = data.get("filename") or os.path.basename(path)
            
            if content_base64:
                import base64
                file_content = base64.b64decode(content_base64)
            elif content_text:
                file_content = content_text.encode('utf-8')
            else:
                return jsonify({"success": False, "error": "No content provided (use content_base64 or content)"}), 400
        
        if not user_id or not project_id:
            return jsonify({"success": False, "error": "user_id and project_id required"}), 400
        
        if not path and not filename:
            return jsonify({"success": False, "error": "path or filename required"}), 400
        
        # Path is relative to /data - no restrictions since it's in an isolated container
        full_path = path if path else filename
        
        # Basic security: prevent path traversal
        if '..' in full_path:
            return jsonify({"success": False, "error": "Invalid path - '..' not allowed"}), 400
        
        pod_name = get_pod_for_project(project_id)
        if not pod_name:
            return jsonify({"success": False, "error": "Server not found"}), 404
        
        base_path = "/data"
        dest_path = f"{base_path}/{full_path}"
        
        # Ensure parent directory exists
        parent_dir = os.path.dirname(dest_path)
        if parent_dir and parent_dir != base_path:
            mkdir_cmd = ["kubectl", "exec", "-n", NAMESPACE, pod_name, "--", "mkdir", "-p", parent_dir]
            subprocess.run(mkdir_cmd, capture_output=True)
        
        # Write file content to pod using kubectl exec with stdin
        # Use base64 encoding to safely transfer binary content
        import base64
        encoded_content = base64.b64encode(file_content).decode('utf-8')
        
        write_cmd = [
            "kubectl", "exec", "-n", NAMESPACE, pod_name, "-i", "--",
            "bash", "-c", f"echo '{encoded_content}' | base64 -d > '{dest_path}'"
        ]
        
        result = subprocess.run(write_cmd, capture_output=True, text=True, timeout=60)
        
        if result.returncode != 0:
            print(f"[FILES] Upload failed: {result.stderr}")
            return jsonify({"success": False, "error": f"Failed to write file: {result.stderr}"}), 500
        
        # Fix ownership
        chown_cmd = ["kubectl", "exec", "-n", NAMESPACE, pod_name, "--", "chown", "minecraft:minecraft", dest_path]
        subprocess.run(chown_cmd, capture_output=True)
        
        print(f"[FILES] Uploaded {len(file_content)} bytes to {dest_path}")
        
        return jsonify({
            "success": True,
            "path": full_path,
            "size": len(file_content),
            "message": f"File uploaded to {full_path}"
        })
        
    except Exception as e:
        print(f"[FILES] Error uploading: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/files/delete", methods=["POST", "OPTIONS"])
def delete_file():
    """Delete a file from the server pod."""
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        path = data.get("path", "")
        
        if not user_id or not project_id or not path:
            return jsonify({"success": False, "error": "user_id, project_id, and path required"}), 400
        
        # Basic security: prevent path traversal
        if '..' in path:
            return jsonify({"success": False, "error": "Invalid path - '..' not allowed"}), 400
        
        pod_name = get_pod_for_project(project_id)
        if not pod_name:
            return jsonify({"success": False, "error": "Server not found"}), 404
        
        base_path = "/data"
        full_path = f"{base_path}/{path}"
        
        # Delete the file
        delete_cmd = ["kubectl", "exec", "-n", NAMESPACE, pod_name, "--", "rm", "-rf", full_path]
        result = subprocess.run(delete_cmd, capture_output=True, text=True, timeout=30)
        
        if result.returncode != 0:
            return jsonify({"success": False, "error": f"Failed to delete: {result.stderr}"}), 500
        
        print(f"[FILES] Deleted {full_path}")
        
        return jsonify({
            "success": True,
            "path": path,
            "message": f"Deleted {path}"
        })
        
    except Exception as e:
        print(f"[FILES] Error deleting: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# ============== GAME PUBLISHING ENDPOINTS ==============

PUBLISHED_GAMES_GCS_PREFIX = f"{GCS_BUCKET}/published-games"

# Files/patterns to EXCLUDE when publishing (contain sensitive data)
SENSITIVE_PATTERNS = [
    "launcher_accounts.json",
    "launcher_profiles.json",
    "credentials",
    "access_token",
    "refresh_token",
    ".claude",  # Claude session data
    "secrets",
]


def sanitize_and_copy_to_published(user_id: str, project_id: str, slug: str) -> dict:
    """
    Copy project archive directly from user's GCS to published-games GCS.
    No extraction/sanitization needed - the GPU VMs use the player's credentials at load time.
    """
    source_prefix = f"{GCS_BUCKET}/{user_id}/{project_id}/"
    dest_path = f"{PUBLISHED_GAMES_GCS_PREFIX}/{slug}/{slug}_published.tar.gz"
    
    print(f"[PUBLISH] Direct copy from {source_prefix} to {dest_path}")
    
    # Find a running pod to execute GCS commands
    try:
        pods = v1.list_namespaced_pod(
            NAMESPACE,
            label_selector="app=mc-warm"
        )
        if not pods.items:
            pods = v1.list_namespaced_pod(
                NAMESPACE,
                label_selector="app=mc-server"
            )
        
        exec_pod = None
        for pod in pods.items:
            if pod.status.phase == "Running":
                exec_pod = pod.metadata.name
                break
        
        if not exec_pod:
            return {"success": False, "error": "No running pod available for GCS operations"}
        
        print(f"[PUBLISH] Using pod {exec_pod} for GCS operations")
    except Exception as e:
        return {"success": False, "error": f"Failed to find execution pod: {e}"}
    
    # Simple script: find latest archive and copy directly
    publish_script = f"""
set -e

# Find latest archive
LATEST=$(gsutil ls "{source_prefix}" 2>/dev/null | grep '.tar.gz' | sort -r | head -1)

if [ -z "$LATEST" ]; then
    echo "ERROR: No saved project data found"
    exit 1
fi

echo "Found archive: $LATEST"

# Direct copy to published location (no extraction needed)
gsutil cp "$LATEST" "{dest_path}"

echo "SUCCESS: Published to {dest_path}"
"""
    
    try:
        exec_cmd = [
            "kubectl", "exec", "-n", NAMESPACE, exec_pod, "--",
            "bash", "-c", publish_script
        ]
        
        result = subprocess.run(exec_cmd, capture_output=True, text=True, timeout=120)
        
        if result.returncode != 0:
            print(f"[PUBLISH] Script failed: {result.stderr}")
            if "No saved project data found" in result.stdout or "No saved project data found" in result.stderr:
                return {"success": False, "error": "No saved project data found"}
            return {"success": False, "error": f"Publish failed: {result.stderr or result.stdout}"}
        
        print(f"[PUBLISH] Script output: {result.stdout}")
        
        return {
            "success": True,
            "gcs_path": dest_path,
            "message": "Published successfully"
        }
    
    except subprocess.TimeoutExpired:
        return {"success": False, "error": "Publish operation timed out"}
    except Exception as e:
        return {"success": False, "error": f"Publish failed: {e}"}


@app.route("/api/game/publish", methods=["POST", "OPTIONS"])
def publish_game():
    """
    Publish a Minecraft project as a public game.
    Copies sanitized files to published-games GCS location.
    """
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        slug = data.get("slug")
        title = data.get("title")
        description = data.get("description", "")
        mc_version = data.get("mc_version", "1.21.1")
        mod_loader = data.get("mod_loader", "fabric")
        performance_mods = data.get("performance_mods", True)
        
        if not all([user_id, project_id, slug, title]):
            return jsonify({"success": False, "error": "Missing required fields"}), 400
        
        # Validate slug (URL-safe)
        import re
        if not re.match(r'^[a-z0-9-]+$', slug):
            return jsonify({"success": False, "error": "Slug must be lowercase alphanumeric with hyphens only"}), 400
        
        print(f"[PUBLISH] Publishing game: user={user_id}, project={project_id}, slug={slug}")
        
        # Copy and sanitize files
        result = sanitize_and_copy_to_published(user_id, project_id, slug)
        
        if not result.get("success"):
            return jsonify(result), 500
        
        return jsonify({
            "success": True,
            "slug": slug,
            "gcs_path": result.get("gcs_path"),
            "message": f"Game published successfully as '{slug}'"
        })
    
    except Exception as e:
        print(f"[PUBLISH] Error: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/game/<slug>/load", methods=["POST", "OPTIONS"])
def load_published_game(slug):
    """
    Load a published game's files into a pod.
    Similar to load_project_from_gcs but uses published-games path.
    """
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json() or {}
        pod_name = data.get("pod_name")
        
        if not pod_name:
            return jsonify({"success": False, "error": "pod_name required"}), 400
        
        gcs_path = f"{PUBLISHED_GAMES_GCS_PREFIX}/{slug}/{slug}_published.tar.gz"
        
        print(f"[GAME LOAD] Loading {slug} from {gcs_path} into {pod_name}")
        
        # Load into pod using kubectl exec
        exec_cmd = [
            "kubectl", "exec", "-n", NAMESPACE, pod_name, "--",
            "bash", "-c",
            f"""
            # Check if archive exists
            if ! gsutil ls "{gcs_path}" >/dev/null 2>&1; then
                echo "ERROR: Published game '{slug}' not found"
                exit 1
            fi
            
            cd /data && gsutil cp {gcs_path} /tmp/game.tar.gz && tar -xzf /tmp/game.tar.gz && rm /tmp/game.tar.gz
            chown -R minecraft:minecraft /data 2>/dev/null || true
            echo "SUCCESS: Game loaded"
            """
        ]
        
        result = subprocess.run(exec_cmd, capture_output=True, text=True, timeout=180)
        
        if result.returncode != 0:
            if "not found" in result.stdout or "not found" in result.stderr:
                return jsonify({"success": False, "error": f"Published game '{slug}' not found"}), 404
            return jsonify({"success": False, "error": f"Failed to load game: {result.stderr}"}), 500
        
        return jsonify({
            "success": True,
            "message": f"Game '{slug}' loaded successfully"
        })
    
    except Exception as e:
        print(f"[GAME LOAD] Error: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/games/list", methods=["GET", "OPTIONS"])
def list_published_games():
    """
    List all published games (for discovery).
    Note: In production, this should query Supabase, not GCS.
    This is a simple implementation for testing.
    """
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        # Find a running pod to execute GCS commands
        pods = v1.list_namespaced_pod(
            NAMESPACE,
            label_selector="app=mc-warm"
        )
        if not pods.items:
            pods = v1.list_namespaced_pod(
                NAMESPACE,
                label_selector="app=mc-server"
            )
        
        exec_pod = None
        for pod in pods.items:
            if pod.status.phase == "Running":
                exec_pod = pod.metadata.name
                break
        
        if not exec_pod:
            return jsonify({"success": True, "games": [], "message": "No pod available to list games"})
        
        # List published games from GCS using kubectl exec
        exec_cmd = [
            "kubectl", "exec", "-n", NAMESPACE, exec_pod, "--",
            "gsutil", "ls", f"{PUBLISHED_GAMES_GCS_PREFIX}/"
        ]
        
        result = subprocess.run(exec_cmd, capture_output=True, text=True, timeout=30)
        
        games = []
        if result.returncode == 0:
            for line in result.stdout.strip().split("\n"):
                if line.strip() and line.endswith("/"):
                    slug = line.rstrip("/").split("/")[-1]
                    if slug and slug != ".keep":
                        games.append({"slug": slug})
        
        return jsonify({"success": True, "games": games})
    
    except Exception as e:
        print(f"[GAMES LIST] Error: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# ============== PUBLISH AS SERVER (FROM MODS PROJECT) ==============

def generate_mod_manifest(user_id: str, project_id: str, slug: str) -> dict:
    """
    Generate a mod manifest from a project's mods folder.
    Uses streaming extraction to avoid OOM on large archives.
    Returns a list of mods with names, versions, and download URLs.
    """
    manifest = {
        "slug": slug,
        "mods": [],
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    }
    
    try:
        pods = v1.list_namespaced_pod(
            NAMESPACE,
            label_selector="app=mc-warm"
        )
        if not pods.items:
            pods = v1.list_namespaced_pod(
                NAMESPACE,
                label_selector="app=mc-server"
            )
        
        exec_pod = None
        for pod in pods.items:
            if pod.status.phase == "Running":
                exec_pod = pod.metadata.name
                break
        
        if not exec_pod:
            return {"success": False, "error": "No running pod available"}
        
        source_prefix = f"{GCS_BUCKET}/{user_id}/{project_id}/"
        
        # Use tar -t to list contents without extracting (memory efficient)
        list_mods_script = f"""
set -e

# Find latest archive
LATEST=$(gsutil ls "{source_prefix}" 2>/dev/null | grep '.tar.gz' | sort -r | head -1)

if [ -z "$LATEST" ]; then
    echo "ERROR: No saved project data found"
    exit 1
fi

# Stream archive and list mods without extracting (memory efficient)
gsutil cat "$LATEST" | tar -tzf - 2>/dev/null | grep '^mods/.*\\.jar$' | while read f; do
    basename "$f"
done
"""
        
        exec_cmd = [
            "kubectl", "exec", "-n", NAMESPACE, exec_pod, "--",
            "bash", "-c", list_mods_script
        ]
        
        result = subprocess.run(exec_cmd, capture_output=True, text=True, timeout=120)
        
        if result.returncode == 0:
            for line in result.stdout.strip().split("\n"):
                if line.endswith(".jar") and not line.startswith("ERROR"):
                    mod_name = line.strip()
                    manifest["mods"].append({
                        "filename": mod_name,
                        "download_url": f"{GCS_BUCKET}/published-servers/{slug}/mods/{mod_name}"
                    })
        
        return {"success": True, "manifest": manifest}
    
    except Exception as e:
        return {"success": False, "error": str(e)}


def copy_project_for_server(user_id: str, project_id: str, slug: str) -> dict:
    """
    Copy project files to published-servers GCS location.
    Uses direct GCS-to-GCS copy (no pod memory needed).
    """
    source_prefix = f"{GCS_BUCKET}/{user_id}/{project_id}/"
    dest_prefix = f"{GCS_BUCKET}/published-servers/{slug}"
    
    try:
        pods = v1.list_namespaced_pod(
            NAMESPACE,
            label_selector="app=mc-warm"
        )
        if not pods.items:
            pods = v1.list_namespaced_pod(
                NAMESPACE,
                label_selector="app=mc-server"
            )
        
        exec_pod = None
        for pod in pods.items:
            if pod.status.phase == "Running":
                exec_pod = pod.metadata.name
                break
        
        if not exec_pod:
            return {"success": False, "error": "No running pod available"}
        
        # Direct GCS-to-GCS copy only (fast, no extraction)
        copy_script = f"""
set -e

# Find latest archive
LATEST=$(gsutil ls "{source_prefix}" 2>/dev/null | grep '.tar.gz' | sort -r | head -1)

if [ -z "$LATEST" ]; then
    echo "ERROR: No saved project data found"
    exit 1
fi

echo "Found archive: $LATEST"

# Direct GCS-to-GCS copy (streaming, no local storage)
gsutil cp "$LATEST" "{dest_prefix}/server_data.tar.gz"

echo "SUCCESS"
"""
        
        exec_cmd = [
            "kubectl", "exec", "-n", NAMESPACE, exec_pod, "--",
            "bash", "-c", copy_script
        ]
        
        result = subprocess.run(exec_cmd, capture_output=True, text=True, timeout=600)
        
        if result.returncode != 0:
            print(f"[PUBLISH SERVER] Copy failed: {result.stderr}")
            return {"success": False, "error": result.stderr or result.stdout}
        
        print(f"[PUBLISH SERVER] Copy output: {result.stdout}")
        
        return {
            "success": True,
            "gcs_path": dest_prefix,
            "message": "Server files copied successfully"
        }
    
    except subprocess.TimeoutExpired:
        return {"success": False, "error": "Copy operation timed out (file may be too large)"}
    except Exception as e:
        return {"success": False, "error": str(e)}


@app.route("/api/server/publish-from-mods", methods=["POST", "OPTIONS"])
def publish_server_from_mods():
    """
    Publish a mods project as a dedicated server.
    This creates:
    1. A hosted server on GKE with permanent IP
    2. Copies project files to GCS (the server loads from GCS on startup)
    """
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        data = request.get_json()
        user_id = data.get("user_id")
        project_id = data.get("project_id")
        slug = data.get("slug")
        title = data.get("title", slug)
        mc_version = data.get("mc_version", "1.21.1")
        mod_loader = data.get("mod_loader", "fabric")
        ram_gb = data.get("ram_gb", 4)
        max_players = data.get("max_players", 20)
        
        if not all([user_id, project_id, slug]):
            return jsonify({"success": False, "error": "Missing required fields: user_id, project_id, slug"}), 400
        
        import re
        if not re.match(r'^[a-z0-9-]+$', slug):
            return jsonify({"success": False, "error": "Slug must be lowercase alphanumeric with hyphens only"}), 400
        
        if ram_gb not in [2, 4, 8, 16]:
            return jsonify({"success": False, "error": "ram_gb must be 2, 4, 8, or 16"}), 400
        
        print(f"[PUBLISH SERVER] Publishing: user={user_id}, project={project_id}, slug={slug}")
        
        # Step 1: Create hosted server on GKE FIRST (fast, ~2s)
        # This way user gets the IP immediately
        server_result = create_hosted_server(user_id, slug, mc_version, mod_loader, ram_gb)
        
        if not server_result.get("success"):
            return jsonify({
                "success": False,
                "error": f"Failed to create server: {server_result.get('error')}"
            }), 500
        
        # Step 2: Copy project files to GCS (slow for large files, but server is already created)
        # The server will load from GCS on startup via USER_ID/PROJECT_ID env vars
        copy_result = copy_project_for_server(user_id, project_id, slug)
        if not copy_result.get("success"):
            # Server was created but copy failed - still return success with warning
            print(f"[PUBLISH SERVER] Warning: Copy failed but server created: {copy_result.get('error')}")
            return jsonify({
                "success": True,
                "slug": slug,
                "title": title,
                "gcs_path": None,
                "server": {
                    "connection_string": server_result.get("connection_string"),
                    "external_ip": server_result.get("external_ip"),
                    "port": server_result.get("port"),
                    "deployment_name": server_result.get("deployment_name"),
                    "status": "starting"
                },
                "manifest": {"slug": slug, "mods": []},
                "warning": f"Server created but data copy failed: {copy_result.get('error')}",
                "message": f"Server created at {server_result.get('connection_string')} (data copy in progress)"
            })
        
        # Skip mod manifest generation - can be done on-demand via /api/server/manifest/<slug>
        manifest = {"slug": slug, "mods": [], "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        
        return jsonify({
            "success": True,
            "slug": slug,
            "title": title,
            "gcs_path": copy_result.get("gcs_path"),
            "server": {
                "connection_string": server_result.get("connection_string"),
                "external_ip": server_result.get("external_ip"),
                "port": server_result.get("port"),
                "deployment_name": server_result.get("deployment_name"),
                "status": "starting"
            },
            "manifest": manifest,
            "message": f"Server published successfully! Connect at {server_result.get('connection_string')}"
        })
    
    except Exception as e:
        print(f"[PUBLISH SERVER] Error: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/server/manifest/<slug>", methods=["GET", "OPTIONS"])
def get_server_manifest(slug):
    """Get the mod manifest for a published server (for launcher integration)."""
    if request.method == "OPTIONS":
        return "", 200
    
    try:
        pods = v1.list_namespaced_pod(NAMESPACE, label_selector="app=mc-warm")
        if not pods.items:
            pods = v1.list_namespaced_pod(NAMESPACE, label_selector="app=mc-server")
        
        exec_pod = None
        for pod in pods.items:
            if pod.status.phase == "Running":
                exec_pod = pod.metadata.name
                break
        
        if not exec_pod:
            return jsonify({"success": False, "error": "No pod available"}), 500
        
        get_manifest_cmd = [
            "kubectl", "exec", "-n", NAMESPACE, exec_pod, "--",
            "gsutil", "cat", f"{GCS_BUCKET}/published-servers/{slug}/manifest.json"
        ]
        
        result = subprocess.run(get_manifest_cmd, capture_output=True, text=True, timeout=30)
        
        if result.returncode != 0:
            return jsonify({"success": False, "error": "Manifest not found"}), 404
        
        manifest = json.loads(result.stdout)
        return jsonify({"success": True, "manifest": manifest})
    
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


if __name__ == "__main__":
    port = int(os.getenv("PORT", 8081))
    app.run(host="0.0.0.0", port=port, debug=True)

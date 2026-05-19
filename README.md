# Minecraft Server Hosting

Auto-scaling Minecraft server infrastructure with AI (Claude Code) integration. Supports Fabric, Forge, and NeoForge across multiple Minecraft versions.

## Architecture

```
[Frontend / API Client]
        ↓
[MC Server API] (Kubernetes Deployment)
  - Creates/deletes Minecraft server pods
  - Handles Claude Code chat integration
  - Warm pool for instant server starts
  - JWT auth via Supabase
        ↓
[Minecraft Server Pods] (one per user project)
  - Runs Minecraft server + Claude Code CLI
  - Supports Fabric/Forge/NeoForge
  - Data persistence via object storage
  - User connects from Minecraft client
```

## Components

### `/api` - Server Management API
Flask API that manages Minecraft server pods in Kubernetes. Handles:
- Creating/starting/stopping servers
- Publishing persistent servers
- Claude Code chat streaming (SSE)
- Warm pod pool for fast starts
- JWT authentication

### `/server-container` - Minecraft Server Container
Docker container that runs the actual Minecraft server:
- Supports Fabric, Forge, and vanilla
- Multi-version (1.7.10 to 1.21.11)
- Warm mode (pre-download, start on demand)
- Data persistence to object storage
- Mod download from Modrinth
- Claude Code integration with CLAUDE.md

### `/session-container` - Full Session Container (Client + Server)
GPU-accelerated Docker container for full Minecraft sessions:
- Runs both client and server
- Multi-version with Java 8/17/21
- Pre-built mod templates (Fabric/Forge/NeoForge)
- X11 display rendering
- Container isolation per user

### `/k8s` - Kubernetes Manifests
- Namespace and RBAC
- API deployment
- API service (LoadBalancer)

### `/sql` - Database Schema
Supabase/PostgreSQL tables for server project management with RLS policies.

## Quick Start

### 1. Build Server Container
```bash
cd server-container
docker build -t mc-server:latest -f Dockerfile.mc-server .
```

### 2. Build API Container
```bash
cd api
docker build -t mc-api:latest .
```

### 3. Deploy to Kubernetes
```bash
# Create namespace and RBAC
kubectl apply -f k8s/namespace-rbac.yaml

# Create secrets (edit k8s/secrets.yaml first)
kubectl apply -f k8s/secrets.yaml

# Deploy API
kubectl apply -f k8s/api-deployment.yaml
kubectl apply -f k8s/api-service.yaml
```

### 4. Set Up Database
Run the SQL files in `/sql` against your Supabase project.

## API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/health` | GET | Health check |
| `/api/server/create` | POST | Create a new Minecraft server |
| `/api/server/start` | POST | Start an existing server |
| `/api/server/stop` | POST | Stop and delete a server |
| `/api/server/status` | POST | Get server status |
| `/api/server/logs` | POST | Get server logs |
| `/api/server/publish` | POST | Publish server with persistent storage |
| `/api/server/hosted/start` | POST | Start a published server |
| `/api/server/hosted/stop` | POST | Stop a published server |
| `/api/chat/stream` | POST | Claude Code chat (SSE) |
| `/api/pool/status` | GET | Warm pool status |

### Create Server Request
```json
{
  "project_id": "uuid",
  "user_id": "uuid",
  "mc_version": "1.21.1",
  "mod_loader": "fabric",
  "ram_gb": 4
}
```

## Supported Versions

| Minecraft | Fabric | Forge | NeoForge |
|-----------|--------|-------|----------|
| 1.21.11   | ✅     | ✅    | ✅       |
| 1.21.4    | ✅     | ✅    | ✅       |
| 1.21.1    | ✅     | ✅    | ✅       |
| 1.20.6    | ✅     | ✅    | ✅       |
| 1.20.4    | ✅     | ✅    | ✅       |
| 1.20.1    | ✅     | ✅    | ❌       |
| 1.19.4    | ✅     | ✅    | ❌       |
| 1.19.2    | ✅     | ✅    | ❌       |
| 1.18.2    | ✅     | ✅    | ❌       |
| 1.16.5    | ✅     | ✅    | ❌       |
| 1.12.2    | ❌     | ✅    | ❌       |
| 1.7.10    | ❌     | ✅    | ❌       |

## Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `MC_VERSION` | Minecraft version | `1.21.1` |
| `MOD_LOADER` | `fabric`, `forge`, or `neoforge` | `fabric` |
| `RAM_GB` | Server RAM in GB | `4` |
| `NAMESPACE` | Kubernetes namespace | `minecraft` |
| `ANTHROPIC_API_KEY` | API key for Claude Code | - |
| `SUPABASE_JWT_SECRET` | JWT secret for auth | - |

## License

MIT

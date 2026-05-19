# Minecraft Server-Only Service

A Docker-based service for creating and managing Minecraft servers with Claude Code AI assistance. Users can create servers, configure them via natural language, add mods, and customize settings - all through an AI chat interface.

## Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                         USER BROWSER                                 │
│  ┌─────────────────────────────────────────────────────────────┐   │
│  │  Next.js Web App (Vercel)                                    │   │
│  │  - /servers - List/create server projects                    │   │
│  │  - /servers/[id] - Edit server via Claude Code chat          │   │
│  └─────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│                      SUPABASE (Cloud)                                │
│  - Auth: User authentication                                         │
│  - Tables: minecraft_server_projects, conversations, messages        │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│                    CPU VM (Docker Host)                              │
│  ┌─────────────────────────────────────────────────────────────┐   │
│  │  Caddy (HTTPS reverse proxy)                                 │   │
│  │  - Auto-SSL via Let's Encrypt                                │   │
│  │  - Routes /api/* to Flask API                                │   │
│  └─────────────────────────────────────────────────────────────┘   │
│  ┌─────────────────────────────────────────────────────────────┐   │
│  │  Flask API Server (container manager)                        │   │
│  │  - Creates/manages Minecraft server containers               │   │
│  │  - Runs Claude Code CLI for AI editing                       │   │
│  │  - Handles save/load to GCS                                  │   │
│  └─────────────────────────────────────────────────────────────┘   │
│  ┌─────────────────────────────────────────────────────────────┐   │
│  │  Minecraft Server Containers (per user/project)              │   │
│  │  - Fabric 1.21.11 server pre-configured                       │   │
│  │  - Isolated per project                                      │   │
│  │  - Ports 25565-25600                                         │   │
│  └─────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│                    LiteLLM Proxy VM                                  │
│  - Proxies Claude API requests to AWS Bedrock                        │
│  - Internal IP: 10.128.0.118:4000                                    │
└─────────────────────────────────────────────────────────────────────┘
```

## Features

- **AI-Powered Server Configuration**: Use natural language to configure your Minecraft server
- **Pre-configured Base Server**: Fabric 1.21.11 with Fabric API ready to go
- **Mod Management**: Ask Claude to install mods from Modrinth/CurseForge
- **Datapack Creation**: Create custom datapacks via AI
- **Isolated Containers**: Each project runs in its own Docker container
- **Persistent Storage**: Projects saved to Google Cloud Storage
- **Version Control**: Save and restore project versions

## Directory Structure

```
server_only_service/
├── docker/
│   ├── Dockerfile.minecraft-server  # Minecraft server container
│   ├── Dockerfile.api               # API server container
│   ├── docker-compose.yml           # Service orchestration
│   ├── Caddyfile                     # HTTPS reverse proxy config
│   ├── server.py                     # Flask API server
│   ├── requirements.txt              # Python dependencies
│   └── env.example                   # Environment variables template
├── scripts/
│   ├── setup-vm.sh                   # VM initial setup script
│   └── deploy.sh                     # Deployment script
├── web/
│   └── servers/
│       ├── page.tsx                  # Server list page
│       └── [projectId]/
│           └── page.tsx              # Server editing page
└── README.md                         # This file
```

## Setup

### 1. Create a GCP VM

```bash
gcloud compute instances create minecraft-servers-vm \
  --zone=us-central1-a \
  --machine-type=e2-standard-4 \
  --image-family=ubuntu-2204-lts \
  --image-project=ubuntu-os-cloud \
  --boot-disk-size=100GB \
  --scopes=storage-rw
```

### 2. Configure Firewall

```bash
gcloud compute firewall-rules create minecraft-server-ports \
  --allow tcp:80,tcp:443,tcp:25565-25600 \
  --target-tags=minecraft-servers

gcloud compute instances add-tags minecraft-servers-vm \
  --zone=us-central1-a \
  --tags=minecraft-servers
```

### 3. SSH and Run Setup

```bash
gcloud compute ssh minecraft-servers-vm --zone=us-central1-a

# Run setup script
curl -fsSL https://raw.githubusercontent.com/your-repo/setup-vm.sh | bash
```

### 4. Deploy Service

```bash
cd /opt/minecraft-servers

# Copy files from this directory
scp -r server_only_service/docker/* user@vm-ip:/opt/minecraft-servers/

# Create .env file
cp env.example .env
nano .env  # Fill in your values

# Deploy
docker compose up -d
```

### 5. Add DNS Record

Add an A record pointing your domain to the VM's external IP:
- `servers.orcaengine.ai` → `VM_EXTERNAL_IP`

### 6. Integrate Web Pages

Copy the web pages to your Next.js app:

```bash
cp -r server_only_service/web/servers/* web/src/app/servers/
```

Add environment variable to your Next.js app:
```
NEXT_PUBLIC_SERVER_API_HOST=servers.orcaengine.ai
```

## API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/health` | GET | Health check |
| `/api/server/create` | POST | Create new server container |
| `/api/server/start` | POST | Start stopped server |
| `/api/server/stop` | POST | Stop running server |
| `/api/server/delete` | DELETE | Delete server container |
| `/api/server/status` | POST | Get server status |
| `/api/server/logs` | POST | Get server logs |
| `/api/server/command` | POST | Send console command |
| `/api/chat/stream` | POST | Stream Claude Code responses |
| `/api/project/save` | POST | Save project to GCS |
| `/api/project/load` | POST | Load project from GCS |
| `/api/project/versions` | POST | List saved versions |
| `/api/servers/list` | POST | List user's servers |

## Supabase Tables

The service uses these tables (created via migration):

- `minecraft_server_projects` - Server project metadata
- `minecraft_server_sessions` - Active editing sessions
- `minecraft_server_conversations` - Claude Code chat history
- `minecraft_server_messages` - Individual chat messages

## Container Specs

Each Minecraft server container:
- **Base Image**: eclipse-temurin:21-jre-jammy
- **Minecraft**: 1.21.11 (Fabric)
- **Memory**: 2GB max heap
- **CPU**: 2 cores max
- **Port**: Dynamically assigned (25565-25600)

## Development

### Local Testing

```bash
cd docker

# Build images
docker compose build

# Run locally
docker compose up

# API available at http://localhost:5000
```

### Updating Minecraft Version

Edit `docker/Dockerfile.minecraft-server`:
```dockerfile
ENV MC_VERSION=1.21.11
ENV FABRIC_LOADER_VERSION=0.16.5
```

Then rebuild and redeploy.

## Troubleshooting

### Container won't start
```bash
docker logs mc-server-<project-id>
```

### Claude Code not working
Check that ANTHROPIC_BASE_URL points to your LiteLLM proxy and it's accessible from the VM.

### GCS upload failing
Ensure the VM has storage-rw scope and is authenticated:
```bash
gcloud auth application-default login
```

## Security Notes

- Minecraft servers run with `online-mode=false` (no auth)
- Each container is isolated via Docker networking
- Projects are stored per-user in GCS
- RLS policies enforce user-only access in Supabase


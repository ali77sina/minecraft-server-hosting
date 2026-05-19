#!/bin/bash
echo "==================================="
echo "Minecraft Server Container Starting"
echo "==================================="
echo "Minecraft Version: 1.21.11"
echo "Mod Loader: Fabric"
echo ""

# The project directory is mounted at /home/minecraft/project
# We'll use this as our server directory
PROJECT_DIR="/home/minecraft/project"
SERVER_DIR="/home/minecraft/server"

# If the project directory is empty, copy server files to it
if [ ! -f "$PROJECT_DIR/fabric-server-launch.jar" ]; then
    echo "First run - copying server files to project directory..."
    cp -r $SERVER_DIR/* $PROJECT_DIR/
    
    # Also copy CLAUDE.md and helper scripts from template
    cp -f /home/minecraft/project-template/CLAUDE.md "$PROJECT_DIR/" 2>/dev/null
    cp -f /home/minecraft/project-template/.claudeignore "$PROJECT_DIR/" 2>/dev/null
    cp -f /home/minecraft/project-template/restart-server.sh "$PROJECT_DIR/" 2>/dev/null
    cp -f /home/minecraft/project-template/view-logs.sh "$PROJECT_DIR/" 2>/dev/null
    chmod +x "$PROJECT_DIR"/*.sh 2>/dev/null
    
    echo "Server files copied to project directory."
fi

cd $PROJECT_DIR

# Initialize server if first run (creates necessary files)
if [ ! -d "world" ]; then
    echo "First run - initializing server..."
    java -Xmx2G -Xms1G -jar fabric-server-launch.jar nogui &
    SERVER_PID=$!
    
    # Wait for server to create world, then stop it
    sleep 30
    kill $SERVER_PID 2>/dev/null
    sleep 5
    echo "Initial setup complete."
fi

# Start server in screen session from project directory
echo "Starting Minecraft server in screen session 'minecraft'..."
screen -dmS minecraft java -Xmx2G -Xms1G -jar fabric-server-launch.jar nogui

echo ""
echo "Server started!"
echo "- View console: screen -r minecraft"
echo "- Detach: Ctrl+A then D"
echo ""

# Keep container running
tail -f /dev/null


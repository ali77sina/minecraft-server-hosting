#!/bin/bash
echo "Stopping Minecraft server..."
screen -S minecraft -X stuff '/stop\n'
sleep 5

echo "Starting Minecraft server..."
cd /home/minecraft/server
screen -dmS minecraft java -Xmx2G -Xms1G -jar fabric-server-launch.jar nogui

echo "Server restarting... Check logs with: screen -r minecraft"
echo "Detach from screen with: Ctrl+A then D"


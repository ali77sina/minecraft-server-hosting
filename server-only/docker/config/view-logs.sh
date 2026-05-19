#!/bin/bash
if [ -f /home/minecraft/server/logs/latest.log ]; then
    tail -100 /home/minecraft/server/logs/latest.log
else
    echo "No logs yet - server may not have started"
fi


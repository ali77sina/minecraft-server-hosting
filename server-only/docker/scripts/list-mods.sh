#!/bin/bash
# list-mods.sh - List installed mods
# Usage: list-mods.sh

MODS_DIR="/home/minecraft/server/mods"

echo "📦 Installed Mods"
echo "================="
echo ""

if [ ! -d "$MODS_DIR" ]; then
    echo "Mods directory not found: $MODS_DIR"
    exit 1
fi

# Count mods
MOD_COUNT=$(ls -1 "$MODS_DIR"/*.jar 2>/dev/null | wc -l)

if [ "$MOD_COUNT" -eq 0 ]; then
    echo "No mods installed."
    echo ""
    echo "To install mods, use:"
    echo "  search-mods.sh <query>     # Find mods"
    echo "  download-mod.sh <slug>     # Install a mod"
    exit 0
fi

echo "Found $MOD_COUNT mod(s):"
echo ""

# List mods with size
for jar in "$MODS_DIR"/*.jar; do
    if [ -f "$jar" ]; then
        NAME=$(basename "$jar")
        SIZE=$(ls -lh "$jar" | awk '{print $5}')
        echo "  📦 $NAME ($SIZE)"
    fi
done

echo ""
echo "Commands:"
echo "  download-mod.sh <slug>  - Install a new mod"
echo "  search-mods.sh <query>  - Search for mods"
echo "  ./restart.sh            - Restart server (required after adding mods)"




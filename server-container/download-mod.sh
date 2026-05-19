#!/bin/bash
# Download mod from Modrinth
# Usage: download-mod.sh <mod-slug> [version]

MOD_SLUG=$1
MC_VERSION=${2:-$MC_VERSION}
LOADER=${3:-$MOD_LOADER}

if [ -z "$MOD_SLUG" ]; then
    echo "Usage: download-mod.sh <mod-slug> [mc-version] [loader]"
    exit 1
fi

MODS_DIR="/home/minecraft/server/mods"
mkdir -p $MODS_DIR

echo "Downloading $MOD_SLUG for MC $MC_VERSION ($LOADER)..."

# Get mod info from Modrinth API
API_URL="https://api.modrinth.com/v2/project/$MOD_SLUG/version"
VERSIONS=$(curl -s "$API_URL")

# Find compatible version
VERSION_INFO=$(echo "$VERSIONS" | jq -r "[.[] | select(.game_versions[] == \"$MC_VERSION\") | select(.loaders[] == \"$LOADER\")] | .[0]")

if [ "$VERSION_INFO" = "null" ] || [ -z "$VERSION_INFO" ]; then
    echo "No compatible version found for $MOD_SLUG"
    exit 1
fi

# Get download URL
DOWNLOAD_URL=$(echo "$VERSION_INFO" | jq -r '.files[0].url')
FILENAME=$(echo "$VERSION_INFO" | jq -r '.files[0].filename')

# Download
wget -O "$MODS_DIR/$FILENAME" "$DOWNLOAD_URL"
echo "Downloaded: $FILENAME"

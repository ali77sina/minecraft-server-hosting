#!/bin/bash
# download-mod.sh - Download mods from Modrinth or CurseForge
# Usage: download-mod.sh <mod-slug-or-id> [version]
#
# Examples:
#   download-mod.sh lithium              # Downloads from Modrinth
#   download-mod.sh thaumcraft           # Will try CurseForge if not on Modrinth
#   download-mod.sh cf:thaumcraft        # Force CurseForge
#   download-mod.sh mr:sodium            # Force Modrinth
#
# Supports both Fabric and Forge mods based on MOD_LOADER env var

set -e

MOD_INPUT="$1"
REQUESTED_VERSION="$2"
MC_VERSION="${MC_VERSION:-1.21.11}"
MOD_LOADER="${MOD_LOADER:-fabric}"
MODS_DIR="/home/minecraft/server/mods"

# CurseForge API key (free tier)
CF_API_KEY="${CURSEFORGE_API_KEY:-\$2a\$10\$bL4bIL5pUWqfcO7KQtnMReakwtfHbNKh6v1uTpKlzhwoueEJQnPnm}"

if [ -z "$MOD_INPUT" ]; then
    echo "Usage: download-mod.sh <mod-slug-or-id> [version]"
    echo ""
    echo "Examples:"
    echo "  download-mod.sh lithium           # Auto-detect source"
    echo "  download-mod.sh thaumcraft        # Auto-detect source"
    echo "  download-mod.sh cf:thaumcraft     # Force CurseForge"
    echo "  download-mod.sh mr:sodium         # Force Modrinth"
    echo ""
    echo "Current settings:"
    echo "  MC Version: $MC_VERSION"
    echo "  Mod Loader: $MOD_LOADER"
    exit 1
fi

# Parse source prefix
SOURCE=""
MOD_SLUG="$MOD_INPUT"
if [[ "$MOD_INPUT" == cf:* ]]; then
    SOURCE="curseforge"
    MOD_SLUG="${MOD_INPUT#cf:}"
elif [[ "$MOD_INPUT" == mr:* ]]; then
    SOURCE="modrinth"
    MOD_SLUG="${MOD_INPUT#mr:}"
fi

echo "🔍 Searching for mod: $MOD_SLUG"
echo "   MC Version: $MC_VERSION"
echo "   Mod Loader: $MOD_LOADER"
echo ""

# Function to download from Modrinth
download_from_modrinth() {
    local slug="$1"
    
    # Get project info
    PROJECT_INFO=$(curl -s "https://api.modrinth.com/v2/project/$slug" 2>/dev/null)
    
    if [ -z "$PROJECT_INFO" ] || echo "$PROJECT_INFO" | jq -e '.error' > /dev/null 2>&1; then
        return 1
    fi
    
    PROJECT_ID=$(echo "$PROJECT_INFO" | jq -r '.id')
    PROJECT_TITLE=$(echo "$PROJECT_INFO" | jq -r '.title')
    
    echo "✓ Found on Modrinth: $PROJECT_TITLE"
    
    # Get compatible versions
    VERSIONS=$(curl -s "https://api.modrinth.com/v2/project/$PROJECT_ID/version?game_versions=%5B%22$MC_VERSION%22%5D&loaders=%5B%22$MOD_LOADER%22%5D" 2>/dev/null)
    
    if [ -z "$VERSIONS" ] || [ "$VERSIONS" = "[]" ]; then
        echo "❌ No compatible version for MC $MC_VERSION + $MOD_LOADER on Modrinth"
        return 1
    fi
    
    VERSION_DATA=$(echo "$VERSIONS" | jq -r '.[0]')
    VERSION_NAME=$(echo "$VERSION_DATA" | jq -r '.version_number')
    FILE_URL=$(echo "$VERSION_DATA" | jq -r '.files[0].url')
    FILE_NAME=$(echo "$VERSION_DATA" | jq -r '.files[0].filename')
    FILE_SIZE=$(echo "$VERSION_DATA" | jq -r '.files[0].size')
    FILE_HASH=$(echo "$VERSION_DATA" | jq -r '.files[0].hashes.sha512')
    
    # Security check
    if [[ ! "$FILE_URL" =~ ^https://cdn\.modrinth\.com/ ]]; then
        echo "❌ Security error: URL not from Modrinth CDN"
        return 1
    fi
    
    echo "📦 Version: $VERSION_NAME"
    echo "📁 File: $FILE_NAME"
    
    # Download
    echo "⬇️  Downloading from Modrinth..."
    curl -L -o "$MODS_DIR/$FILE_NAME" "$FILE_URL"
    
    # Verify hash
    if [ "$FILE_HASH" != "null" ] && [ -n "$FILE_HASH" ]; then
        ACTUAL_HASH=$(sha512sum "$MODS_DIR/$FILE_NAME" | cut -d' ' -f1)
        if [ "$ACTUAL_HASH" = "$FILE_HASH" ]; then
            echo "✓ Hash verified"
        else
            echo "❌ Hash mismatch!"
            rm -f "$MODS_DIR/$FILE_NAME"
            return 1
        fi
    fi
    
    echo ""
    echo "✅ Successfully installed: $PROJECT_TITLE"
    return 0
}

# Function to download from CurseForge
download_from_curseforge() {
    local slug="$1"
    
    # Map mod loader to CurseForge modLoaderType
    local loader_type
    case "$MOD_LOADER" in
        "forge") loader_type="1" ;;
        "fabric") loader_type="4" ;;
        "neoforge") loader_type="6" ;;
        *) loader_type="1" ;;
    esac
    
    # Search for mod
    echo "🔍 Searching CurseForge..."
    SEARCH_RESULT=$(curl -s -H "x-api-key: $CF_API_KEY" \
        "https://api.curseforge.com/v1/mods/search?gameId=432&searchFilter=$slug&classId=6&sortField=2&sortOrder=desc" 2>/dev/null)
    
    if [ -z "$SEARCH_RESULT" ] || ! echo "$SEARCH_RESULT" | jq -e '.data[0]' > /dev/null 2>&1; then
        echo "❌ Mod '$slug' not found on CurseForge"
        return 1
    fi
    
    # Get first result
    MOD_DATA=$(echo "$SEARCH_RESULT" | jq -r '.data[0]')
    MOD_ID=$(echo "$MOD_DATA" | jq -r '.id')
    MOD_NAME=$(echo "$MOD_DATA" | jq -r '.name')
    
    echo "✓ Found on CurseForge: $MOD_NAME (ID: $MOD_ID)"
    
    # Get files for this MC version
    FILES_RESULT=$(curl -s -H "x-api-key: $CF_API_KEY" \
        "https://api.curseforge.com/v1/mods/$MOD_ID/files?gameVersion=$MC_VERSION&modLoaderType=$loader_type" 2>/dev/null)
    
    # If no files for exact version, try without loader filter
    if [ -z "$FILES_RESULT" ] || [ "$(echo "$FILES_RESULT" | jq '.data | length')" = "0" ]; then
        FILES_RESULT=$(curl -s -H "x-api-key: $CF_API_KEY" \
            "https://api.curseforge.com/v1/mods/$MOD_ID/files?gameVersion=$MC_VERSION" 2>/dev/null)
    fi
    
    if [ -z "$FILES_RESULT" ] || [ "$(echo "$FILES_RESULT" | jq '.data | length')" = "0" ]; then
        echo "❌ No compatible version for MC $MC_VERSION on CurseForge"
        return 1
    fi
    
    # Get latest file
    FILE_DATA=$(echo "$FILES_RESULT" | jq -r '.data[0]')
    FILE_ID=$(echo "$FILE_DATA" | jq -r '.id')
    FILE_NAME=$(echo "$FILE_DATA" | jq -r '.fileName')
    DOWNLOAD_URL=$(echo "$FILE_DATA" | jq -r '.downloadUrl')
    
    # CurseForge sometimes returns null for downloadUrl (requires browser)
    if [ "$DOWNLOAD_URL" = "null" ] || [ -z "$DOWNLOAD_URL" ]; then
        # Construct URL manually
        DOWNLOAD_URL="https://edge.forgecdn.net/files/$(echo $FILE_ID | cut -c1-4)/$(echo $FILE_ID | cut -c5-)/$FILE_NAME"
    fi
    
    echo "📦 File: $FILE_NAME"
    echo "⬇️  Downloading from CurseForge..."
    
    # Download with proper headers
    curl -L -H "x-api-key: $CF_API_KEY" -o "$MODS_DIR/$FILE_NAME" "$DOWNLOAD_URL"
    
    # Verify file was downloaded
    if [ ! -s "$MODS_DIR/$FILE_NAME" ]; then
        echo "❌ Download failed - file is empty"
        rm -f "$MODS_DIR/$FILE_NAME"
        return 1
    fi
    
    echo ""
    echo "✅ Successfully installed: $MOD_NAME"
    return 0
}

# Create mods directory if needed
mkdir -p "$MODS_DIR"

# Try to download based on source preference
if [ "$SOURCE" = "modrinth" ]; then
    if ! download_from_modrinth "$MOD_SLUG"; then
        echo "❌ Failed to download from Modrinth"
        exit 1
    fi
elif [ "$SOURCE" = "curseforge" ]; then
    if ! download_from_curseforge "$MOD_SLUG"; then
        echo "❌ Failed to download from CurseForge"
        exit 1
    fi
else
    # Auto-detect: try Modrinth first, then CurseForge
    echo "Trying Modrinth first..."
    if download_from_modrinth "$MOD_SLUG"; then
        echo ""
        echo "⚠️  Remember to restart the server: ./restart.sh"
        exit 0
    fi
    
    echo ""
    echo "Not found on Modrinth, trying CurseForge..."
    if download_from_curseforge "$MOD_SLUG"; then
        echo ""
        echo "⚠️  Remember to restart the server: ./restart.sh"
        exit 0
    fi
    
    echo ""
    echo "❌ Mod '$MOD_SLUG' not found on Modrinth or CurseForge"
    echo ""
    echo "Try searching with:"
    echo "  search-mods.sh $MOD_SLUG"
    exit 1
fi

echo ""
echo "⚠️  Remember to restart the server: ./restart.sh"

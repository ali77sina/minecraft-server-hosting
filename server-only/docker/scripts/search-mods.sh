#!/bin/bash
# search-mods.sh - Search for mods on Modrinth
# Usage: search-mods.sh <query> [limit]
#
# Examples:
#   search-mods.sh optimization          # Find optimization mods
#   search-mods.sh minimap               # Find minimap mods
#   search-mods.sh "world generation"    # Find worldgen mods

QUERY="$1"
LIMIT="${2:-10}"
MC_VERSION="${MC_VERSION:-1.21.11}"

if [ -z "$QUERY" ]; then
    echo "Usage: search-mods.sh <query> [limit]"
    echo ""
    echo "Examples:"
    echo "  search-mods.sh optimization"
    echo "  search-mods.sh minimap"
    echo "  search-mods.sh performance"
    echo "  search-mods.sh \"world generation\""
    echo ""
    echo "Popular mod categories:"
    echo "  - optimization (Lithium, Sodium, etc.)"
    echo "  - utility (minimaps, inventory management)"
    echo "  - worldgen (terrain, structures)"
    echo "  - decoration (furniture, blocks)"
    echo "  - technology (machines, automation)"
    echo "  - magic (spells, enchantments)"
    exit 1
fi

echo "🔍 Searching Modrinth for: $QUERY"
echo "   (Filtered for MC $MC_VERSION + Fabric, server-side compatible)"
echo ""

# URL encode the query
ENCODED_QUERY=$(echo -n "$QUERY" | jq -sRr @uri)

# Search with filters for Fabric and server-side mods
FACETS='[["project_type:mod"],["categories:fabric"],["server_side:optional","server_side:required"]]'
ENCODED_FACETS=$(echo -n "$FACETS" | jq -sRr @uri)

RESULTS=$(curl -s "https://api.modrinth.com/v2/search?query=$ENCODED_QUERY&facets=$ENCODED_FACETS&limit=$LIMIT" 2>/dev/null)

TOTAL=$(echo "$RESULTS" | jq -r '.total_hits')
HITS=$(echo "$RESULTS" | jq -r '.hits')

if [ "$TOTAL" = "0" ] || [ -z "$HITS" ]; then
    echo "No mods found matching '$QUERY'"
    echo ""
    echo "Try a different search term or check spelling."
    exit 0
fi

echo "Found $TOTAL mods (showing top $LIMIT):"
echo ""

# Display results in a nice format
echo "$HITS" | jq -r '.[] | "📦 \(.title) (\(.slug))\n   \(.description | .[0:80])...\n   ⬇️  \(.downloads | tostring | gsub("(?<n>[0-9])(?=([0-9]{3})+$)"; "\(.n),")) downloads\n   🎮 MC: \(.versions[-3:]? // .versions | join(", "))\n"'

echo ""
echo "To install a mod, use:"
echo "  download-mod.sh <slug>"
echo ""
echo "Example:"
echo "  download-mod.sh lithium"




#!/usr/bin/env bash
#
# Build the kitchen-sink Tailwind CSS shipped in src/static/vendor/.
#
# Why this exists: AI-generated page code can use any utility class at
# runtime. Tailwind's normal content-scanning purge would strip them. So
# we enumerate the full Tailwind v3 utility surface ourselves and feed
# the literal class names to Tailwind as a synthetic content file.
#
# Requires the Tailwind v3 standalone CLI. Download once:
#   curl -sL -o /tmp/tailwindcss \
#     https://github.com/tailwindlabs/tailwindcss/releases/download/v3.4.19/tailwindcss-macos-arm64
#   chmod +x /tmp/tailwindcss
# (Adjust the URL for your platform — see github.com/tailwindlabs/tailwindcss/releases)
#
# Usage: ./build.sh [path/to/tailwindcss]
#
set -euo pipefail

cd "$(dirname "$0")"

TAILWIND_BIN="${1:-/tmp/tailwindcss}"
if [ ! -x "$TAILWIND_BIN" ]; then
    echo "Tailwind CLI not found at $TAILWIND_BIN" >&2
    echo "Download from https://github.com/tailwindlabs/tailwindcss/releases" >&2
    exit 1
fi

VERSION="$("$TAILWIND_BIN" --help 2>&1 | head -1 | awk '{print $NF}' | sed 's/^v//')"
echo "Building with tailwindcss v$VERSION"

python3 generate_classes.py
"$TAILWIND_BIN" -c tailwind.config.js -i input.css -o tailwind-"$VERSION".css --minify

DEST="../../src/static/vendor/tailwind-$VERSION.css"
mv "tailwind-$VERSION.css" "$DEST"
SHA=$(shasum -a 256 "$DEST" | awk '{print $1}')

echo
echo "Built: $DEST"
echo "Size:  $(wc -c < "$DEST") bytes ($(gzip -c "$DEST" | wc -c) gzipped)"
echo "SHA256: $SHA"
echo
echo "Update src/static/vendor/MANIFEST.md with the new SHA if version changed."

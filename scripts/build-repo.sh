#!/bin/sh
# Regenerate the published Kodi repository and its index.
set -eu
cd "$(dirname "$0")/.."
exec python3 scripts/package_addons.py repo

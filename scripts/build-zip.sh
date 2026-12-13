#!/bin/sh
# Build standalone Kodi add-on packages.
set -eu
cd "$(dirname "$0")/.."
exec python3 scripts/package_addons.py dist

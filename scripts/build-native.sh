#!/bin/sh
# Build all supported InputStream variants. Each include path contains kodi/.
set -eu
cd "$(dirname "$0")/.."
: "${KODI21_INCLUDE:?Set KODI21_INCLUDE to the Kodi 21 SDK include directory}"
: "${KODI22_INCLUDE:?Set KODI22_INCLUDE to the Kodi 22 SDK include directory}"
ZIG=${ZIG:-zig}
out=dist/native
mkdir -p "$out"
for kodi in 21 22; do
    include=$KODI21_INCLUDE
    if [ "$kodi" = 22 ]; then include=$KODI22_INCLUDE; fi
    for target in x86_64-linux-gnu.2.28 aarch64-linux-gnu.2.28 arm-linux-gnueabihf.2.28; do
        cpu=${target%%-*}
        set --
        if [ "$cpu" = arm ]; then set -- -mcpu=generic+v7a+vfp3d16; fi
        echo "Building InputStream for Kodi $kodi on $cpu"
        "$ZIG" c++ -target "$target" "$@" -std=c++17 -O2 -DNDEBUG \
            -fvisibility=hidden -fvisibility-inlines-hidden -fPIC -shared -s -pthread \
            -I"$include" native/soloist.cpp -o "$out/soloist-$kodi-$cpu.so"
    done
done
cp native/soloist.cpp scripts/build-native.sh "$out/"

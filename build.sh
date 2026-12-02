#!/bin/sh
# Cross-compile NFSDualSenseTriggers.asi (64-bit Windows DLL) with MinGW-w64.
#
# The version comes from git: the tag (v0.5.0 -> 0.5.0), or tag + commits since + hash
# between releases (0.5.0-3-gabc1234), with "-dirty" for uncommitted changes.
# Override with VERSION=... ./build.sh
set -eu
cd "$(dirname "$0")"
VERSION="${VERSION:-$(git describe --tags --always --dirty 2>/dev/null || echo dev)}"
VERSION="${VERSION#v}"
mkdir -p build
x86_64-w64-mingw32-g++ -std=c++17 -O2 -s -Wall -Wextra -shared \
    -static -static-libgcc -static-libstdc++ \
    -DNFSDST_VERSION="\"$VERSION\"" \
    -o build/NFSDualSenseTriggers.asi src/main.cpp \
    -lsetupapi -lhid
echo "built build/NFSDualSenseTriggers.asi (version $VERSION)"

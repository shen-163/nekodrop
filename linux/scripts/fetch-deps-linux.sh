#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
#
# Fetch what the Linux port builds from, into third_party/ — the same directory
# the Windows build uses, so one checkout serves both.
#
#   winawdl   the AirDrop engine (MIT) that both ports run. Pinned to the exact
#             commit scripts/fetch-deps.ps1 uses; the Linux build does not fork
#             it, it stages and patches the same tree.
#   owl       the AWDL daemon (GPL-3.0). winawdl vendors the same project as a
#             submodule; on Windows it is wrapped in a Windows I/O layer, on
#             Linux its own daemon runs unchanged.
#
# Everything is checked out at a fixed commit, so a build is reproducible and
# a patch script fails loudly instead of drifting with upstream.
set -eu

repo=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
tp="$repo/third_party"

# The commits scripts/fetch-deps.ps1 pins (keep the two files in step).
WINAWDL_COMMIT=0db7031589dc2bca03c0893db341176376962047
OWL_COMMIT=da255a70f221784c836d943dd3f243bc798f223b

# A mirror for networks where github.com is slow; GH_MIRROR=https://host/
: "${GH_MIRROR:=}"

fetch() {
  name=$1 url=$2 commit=$3
  dir="$tp/$name"
  if [ ! -d "$dir/.git" ]; then
    echo "cloning $name"
    git clone --quiet "$GH_MIRROR$url" "$dir"
  fi
  git -C "$dir" fetch --quiet origin || true
  git -C "$dir" checkout --quiet "$commit"
  echo "$name @ $(git -C "$dir" rev-parse --short HEAD)"
}

mkdir -p "$tp"
fetch winawdl https://github.com/raph559/winawdl.git "$WINAWDL_COMMIT"
fetch owl https://github.com/seemoo-lab/owl.git "$OWL_COMMIT"

# OWL keeps its radiotap parser in a submodule. Fetch it explicitly so the
# build does not depend on `git submodule` recursing into a shallow clone.
if [ -f "$tp/owl/.gitmodules" ] && [ ! -e "$tp/owl/radiotap/radiotap.c" ]; then
  echo "fetching OWL's radiotap parser"
  rm -rf "$tp/owl/radiotap"
  git clone --quiet --depth 1 https://github.com/radiotap/radiotap-library.git \
    "$tp/owl/radiotap"
fi

echo
echo "dependencies are in $tp"

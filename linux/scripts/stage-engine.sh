#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
#
# Stage the AirDrop engine the Linux client runs.
#
# The engine is winawdl's airdrop/ (MIT), not a fork: this copies the pinned
# tree and applies the same patch the Windows installer applies
# (scripts/patch-engine.py), then the Linux-only patch
# (linux/scripts/patch-engine-linux.py). The result is what the Windows build
# puts in build/stage/airdrop, plus a Linux netif.py and BlueZ beacon.
#
#   linux/scripts/stage-engine.sh [destination]
#
# With no destination it writes linux/airdrop/, which is where a checkout's
# client looks for it.
set -eu
repo=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
src="$repo/third_party/winawdl/airdrop"
dest=${1:-"$repo/linux/airdrop"}

if [ ! -f "$src/engine.py" ]; then
  echo "the pinned winawdl is not fetched; run linux/scripts/fetch-deps-linux.sh" >&2
  exit 1
fi
if [ -e "$dest" ] && [ "$dest" != "$repo/linux/airdrop" ] && [ -n "$(ls -A "$dest" 2>/dev/null)" ]; then
  echo "$dest is not empty; refusing to overwrite it" >&2
  exit 1
fi

rm -rf "$dest"
mkdir -p "$dest"
cp -a "$src"/. "$dest"/
rm -rf "$dest/__pycache__" "$dest/tests/__pycache__"

echo "patching the shared changes"
python3 -I "$repo/scripts/patch-engine.py" "$dest"
echo "patching the Linux changes"
python3 -I "$repo/linux/scripts/patch-engine-linux.py" "$dest"

# The engine's own test suite is not part of a run, but keeping it makes a
# staged tree inspectable and lets test_engine.py's sibling checks work.
echo "staged $dest"

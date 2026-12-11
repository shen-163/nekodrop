#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
#
# Build everything a runnable Linux copy needs, in order:
#
#   1. fetch-deps-linux.sh  pinned winawdl (engine) and OWL (AWDL daemon)
#   2. build-owl.sh         compile owl
#   3. stage-engine.sh      copy + patch the AirDrop engine
#
# After this, `linux/bin/nekodrop doctor` should say the engine and OWL are
# found. Use --offline to skip the fetch when third_party/ is already there.
set -eu
repo=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
offline=0
for arg in "$@"; do
  case "$arg" in
    --offline) offline=1 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "unknown argument: $arg" >&2; exit 2 ;;
  esac
done

if [ "$offline" -eq 0 ]; then
  echo "=== dependencies"
  sh "$repo/linux/scripts/fetch-deps-linux.sh"
fi
echo "=== OWL"
sh "$repo/linux/scripts/build-owl.sh"
echo "=== AirDrop engine"
sh "$repo/linux/scripts/stage-engine.sh"

echo
echo "built:"
echo "  owl      $repo/build/owl/owl"
echo "  engine   $repo/linux/airdrop/engine.py"
echo
echo "try: $repo/linux/bin/nekodrop doctor"

#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
#
# Build OWL (the AWDL daemon) for this machine.
#
# OWL is plain C with libpcap, libev and libnl-3; every distribution packages
# those. The result is one binary, `owl`, which the Linux client starts:
#
#     build/owl/owl -i wlan0 -c 44 -h awdl0
#
# Nothing is installed: the binary stays under build/ and `nekodrop paths`
# points at it, which is what makes "clone and run" possible.
set -eu

repo=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
src="$repo/third_party/owl"
build="$repo/build/owl"

if [ ! -d "$src/src" ]; then
  echo "OWL is not fetched; run linux/scripts/fetch-deps-linux.sh first" >&2
  exit 1
fi

missing=""
check() {
  if ! pkg-config --exists "$1" 2>/dev/null && [ ! -e "/usr/include/$2" ]; then
    missing="$missing $1"
  fi
}
check libpcap pcap.h
check libev ev.h # libev ships no .pc on some distributions, so the header is checked too
check libnl-3.0 libnl3/netlink/netlink.h
if [ -n "$missing" ]; then
  cat >&2 <<MSG
Missing build dependencies:$missing

  Debian/Ubuntu  sudo apt install build-essential cmake pkg-config \\
                   libpcap-dev libev-dev libnl-3-dev libnl-genl-3-dev libnl-route-3-dev
  Fedora         sudo dnf install gcc cmake pkgconf-pkg-config \\
                   libpcap-devel libev-devel libnl3-devel
  Arch           sudo pacman -S --needed base-devel cmake pkgconf \\
                   libpcap libev libnl
  openSUSE       sudo zypper install gcc cmake pkg-config libpcap-devel libev-devel libnl3-devel
MSG
  exit 1
fi

# OWL's top-level CMakeLists adds googletest and its tests unconditionally.
# The port needs neither, and the gtest submodule is not worth fetching just to
# configure. Compile the daemon's own sources directly with the same flags.
mkdir -p "$build"
cc=${CC:-cc}
sources="
  $src/src/log.c $src/src/state.c $src/src/election.c $src/src/sync.c
  $src/src/channel.c $src/src/schedule.c $src/src/tx.c $src/src/rx.c
  $src/src/frame.c $src/src/crc32.c $src/src/wire.c $src/src/peers.c
  $src/src/version.c $src/src/hashmap.c $src/src/siphash24.c
  $src/src/circular_buffer.c $src/radiotap/radiotap.c
  $src/daemon/io.c $src/daemon/core.c $src/daemon/netutils.c $src/daemon/owl.c
"
# libev is looked up by pkg-config when the distribution ships a .pc (Debian,
# Fedora); Arch does not, so its libraries are named directly in that case.
pc="libpcap libnl-3.0 libnl-genl-3.0 libnl-route-3.0"
if pkg-config --exists libev 2>/dev/null; then
  pc="$pc libev"
  ev_libs=""
else
  ev_libs="-lev"
fi
cflags=$(pkg-config --cflags $pc)
libs="$(pkg-config --libs $pc) $ev_libs"

# OWL is 2018-era C and newer compilers do warn about it (11 warnings with
# GCC 16: maybe-uninitialized locals in netutils.c/io.c, unchecked
# pcap_set_* return values). This port does not fork OWL, so those stay
# upstream's rather than being patched here: a local patch would have to be
# rebased on every OWL update and would hide the same warnings from upstream.
echo "building OWL from $src"
# shellcheck disable=SC2086
$cc -std=gnu11 -O2 -Wall -Wextra \
  -Wno-address-of-packed-member -Wno-unused-parameter -Wno-sign-compare \
  -Wno-missing-field-initializers -Wno-stringop-truncation \
  -D_BSD_SOURCE -D_DEFAULT_SOURCE -DRADIOTAP_SUPPORT_OVERRIDES \
  -I"$src/src" -I"$src/radiotap" -I"$src/daemon" $cflags \
  $sources -o "$build/owl" $libs -lm

# A copy under the name the Windows build uses, so one client setting can
# point at either daemon.
ln -sf owl "$build/awdld"
echo "built $build/owl"

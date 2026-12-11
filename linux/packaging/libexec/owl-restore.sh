#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
#
# Give the Wi-Fi card back after OWL exits, however it exited.
#
# OWL leaves the interface in monitor mode and the TAP device behind. Without
# this, turning AirDrop off would leave the computer without Wi-Fi until the
# next reboot -- the Linux version of the Windows client's "give the card back".
set -u
conf=${NEKODROP_OWL_CONF:-/etc/nekodrop/owl.conf}
interface=
if [ -r "$conf" ]; then
  interface=$(sed -n 's/^interface=//p' "$conf" | head -1)
fi
if [ -z "$interface" ]; then
  for entry in /sys/class/net/*; do
    if [ -d "$entry/phy80211" ]; then
      interface=$(basename "$entry")
      break
    fi
  done
fi

if [ -n "$interface" ] && command -v iw >/dev/null 2>&1; then
  # managed is the normal station mode; if the phy does not list it the card
  # is not a normal Wi-Fi card and iw says why in the journal.
  iw dev "$interface" set type managed 2>/dev/null || true
  ip link set "$interface" up 2>/dev/null || true
fi
if [ -n "$interface" ] && command -v nmcli >/dev/null 2>&1; then
  nmcli device set "$interface" managed yes >/dev/null 2>&1 || true
  nmcli device connect "$interface" >/dev/null 2>&1 || true
fi
exit 0

#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
#
# Start OWL with the arguments the client left in /etc/nekodrop/owl.conf.
# Kept a shell script (not a systemd EnvironmentFile) so the interface and
# channel can change without editing the unit, and so a failure prints one
# readable line to the journal.
set -eu
conf=${NEKODROP_OWL_CONF:-/etc/nekodrop/owl.conf}
owl=${NEKODROP_OWL:-/usr/libexec/nekodrop/owl}
awdl_name=awdl0
interface=
channel=6

if [ -r "$conf" ]; then
  while IFS='=' read -r key value; do
    case "$key" in
      ''|\#*) continue ;;
      interface) interface=$value ;;
      channel) channel=$value ;;
      awdl_interface) awdl_name=$value ;;
    esac
  done < "$conf"
fi

if [ -z "$interface" ]; then
  # No client choice yet: take the first wireless interface the kernel knows.
  for entry in /sys/class/net/*; do
    if [ -d "$entry/wireless" ] || [ -d "$entry/phy80211" ]; then
      interface=$(basename "$entry")
      break
    fi
  done
fi
if [ -z "$interface" ]; then
  echo "nekodrop-owl: no wireless interface" >&2
  exit 1
fi

# NetworkManager must let go of the interface; otherwise nl80211 refuses the
# monitor-mode change and OWL exits with "Could not put device in monitor mode".
if command -v nmcli >/dev/null 2>&1; then
  nmcli device set "$interface" managed no >/dev/null 2>&1 || true
fi

echo "nekodrop-owl: owl -i $interface -c $channel -h $awdl_name"
exec "$owl" -i "$interface" -c "$channel" -h "$awdl_name"

#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
#
# Build a .deb from a checkout, with no network and no packaging helper beyond
# dpkg-deb (present on every Debian system). The result is a normal package:
# files under /usr, a systemd unit, a polkit rule and a desktop entry, so the
# client can take the card without sudo.
#
#   linux/packaging/build-deb.sh [--arch amd64] [--version 2.9.8]
#
# It does NOT rebuild OWL or the engine: run
#   linux/scripts/fetch-deps-linux.sh
#   linux/scripts/build-owl.sh
#   linux/scripts/stage-engine.sh
# first (scripts/build-linux.sh does all three).
set -eu

repo=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
package=nekodrop
version=${VERSION:-2.9.8}
arch=amd64
out=${OUT:-"$repo/build/packages"}
stage="$repo/build/deb/$package"

while [ $# -gt 0 ]; do
  case "$1" in
    --arch) arch=$2; shift 2 ;;
    --version) version=$2; shift 2 ;;
    --out) out=$2; shift 2 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

libexec="$repo/build/owl/owl"
engine="$repo/linux/airdrop"
if [ ! -x "$libexec" ]; then
  echo "owl is not built; run linux/scripts/build-owl.sh" >&2
  exit 1
fi
if [ ! -f "$engine/engine.py" ]; then
  echo "the engine is not staged; run linux/scripts/stage-engine.sh" >&2
  exit 1
fi

rm -rf "$stage"
mkdir -p "$stage/DEBIAN" \
         "$stage/usr/bin" \
         "$stage/usr/lib/nekodrop" \
         "$stage/usr/libexec/nekodrop" \
         "$stage/usr/lib/systemd/system" \
         "$stage/usr/share/nekodrop/airdrop" \
         "$stage/usr/share/nekodrop/licenses" \
         "$stage/usr/share/polkit-1/rules.d" \
         "$stage/usr/share/applications" \
         "$stage/usr/share/icons/hicolor/scalable/apps" \
         "$stage/etc/nekodrop" \
         "$stage/usr/share/doc/$package"

# The client package: pure Python, no compiled extension, so one .deb serves
# every architecture Python runs on. The engine is data, not a module.
install -m 0755 "$repo/linux/bin/nekodrop" "$stage/usr/bin/nekodrop"
install -m 0755 "$repo/linux/bin/nekodrop-beacon" "$stage/usr/bin/nekodrop-beacon"
# The package must sit in .../python/nekodrop/, not be flattened into
# .../python/: the launcher imports `nekodrop.cli`, so the directory name is
# part of the import path.
mkdir -p "$stage/usr/lib/nekodrop/python/nekodrop"
cp -a "$repo/linux/nekodrop/." "$stage/usr/lib/nekodrop/python/nekodrop/"
find "$stage/usr/lib/nekodrop/python" -name '__pycache__' -prune -exec rm -rf {} +

# OWL and the two scripts the unit runs. owl-restore.sh is what gives the card
# back to NetworkManager when AirDrop turns off or crashes.
install -m 0755 "$libexec" "$stage/usr/libexec/nekodrop/owl"
install -m 0755 "$repo/linux/packaging/libexec/owl.sh" "$stage/usr/libexec/nekodrop/owl.sh"
install -m 0755 "$repo/linux/packaging/libexec/owl-restore.sh" \
  "$stage/usr/libexec/nekodrop/owl-restore.sh"

cp -a "$engine"/. "$stage/usr/share/nekodrop/airdrop/"
rm -rf "$stage/usr/share/nekodrop/airdrop/tests" \
       "$stage/usr/share/nekodrop/airdrop/__pycache__"

install -m 0644 "$repo/linux/packaging/systemd/nekodrop-owl.service" \
  "$stage/usr/lib/systemd/system/nekodrop-owl.service"
install -m 0644 "$repo/linux/packaging/polkit/50-nekodrop-owl.rules" \
  "$stage/usr/share/polkit-1/rules.d/50-nekodrop-owl.rules"
install -m 0644 "$repo/linux/packaging/desktop/nekodrop.desktop" \
  "$stage/usr/share/applications/nekodrop.desktop"
install -m 0644 "$repo/linux/packaging/desktop/nekodrop-send.desktop" \
  "$stage/usr/share/applications/nekodrop-send.desktop"
install -m 0644 "$repo/linux/packaging/systemd/nekodrop-owl.conf" \
  "$stage/etc/nekodrop/owl.conf"

install -m 0644 "$repo/LICENSE" "$stage/usr/share/nekodrop/licenses/nekodrop-GPL-2.0.txt"
install -m 0644 "$repo/linux/airdrop/LICENSE" \
  "$stage/usr/share/nekodrop/licenses/airdrop-engine-MIT.txt"
if [ -f "$repo/third_party/owl/COPYING" ]; then
  install -m 0644 "$repo/third_party/owl/COPYING" \
    "$stage/usr/share/nekodrop/licenses/OWL-GPL-3.0.txt"
fi

installed_size=$(du -sk "$stage" | cut -f1)
# Unquoted on purpose: $package/$version/$arch/$installed_size are expanded.
# Never put a backtick or $( ) in this body, or it runs while building.
cat > "$stage/DEBIAN/control" <<CONTROL
Package: $package
Version: $version
Section: net
Priority: optional
Architecture: $arch
Depends: python3 (>= 3.10), iw, iproute2, systemd | systemd-standalone-sysusers
Recommends: bluez | bluez-utils, libnotify-bin, python3-gi, gir1.2-gtk-3.0, network-manager, gir1.2-ayatanaappindicator3-0.1 | gir1.2-appindicator3-0.1
Suggests: openssl
Installed-Size: $installed_size
Maintainer: nekodrop contributors <noreply@github.com>
Homepage: https://github.com/zheznanohana/nekodrop
Description: AirDrop for Linux through the built-in Wi-Fi card
 nekodrop speaks Apple's AWDL protocol on a normal laptop Wi-Fi card and
 presents the computer in the AirDrop list of nearby iPhones, iPads and Macs.
 It receives and sends files without an app on the Apple device, by running
 OWL (the open AWDL implementation) and winawdl's AirDrop engine.
 .
 Only iw, iproute2 and systemd are hard requirements: without Bluetooth the
 computer still receives from an iPhone whose share sheet is open, without
 libnotify there are no desktop notifications, and without PyGObject there is
 no tray icon. The nekodrop doctor command says which of those are missing.
 .
 This package installs a systemd unit that takes the Wi-Fi card only while
 AirDrop is on, controlled by an active local user through polkit, so the
 desktop client needs no root privileges. The card is returned to
 NetworkManager when AirDrop is turned off.
CONTROL

cat > "$stage/DEBIAN/postinst" <<'POSTINST'
#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
set -e
if [ "$1" = "configure" ]; then
  # The unit is enabled at boot but stays stopped until the client starts it.
  if command -v systemctl >/dev/null 2>&1; then
    systemctl daemon-reload || true
  fi
  if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications || true
  fi
  # Packaged installs run `nekodrop doctor` once; a failure is information,
  # not a reason to fail the install (no Wi-Fi card, container, ...).
  if command -v nekodrop >/dev/null 2>&1; then
    nekodrop doctor >/dev/null 2>&1 || true
  fi
fi
exit 0
POSTINST

cat > "$stage/DEBIAN/prerm" <<'PRERM'
#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
set -e
if [ "$1" = "remove" ] || [ "$1" = "upgrade" ]; then
  # Stop OWL before its files go, which also runs owl-restore.sh and gives the
  # Wi-Fi card back. Without this an upgrade could leave the card in monitor
  # mode with no daemon and no Wi-Fi.
  if command -v systemctl >/dev/null 2>&1; then
    systemctl stop nekodrop-owl.service >/dev/null 2>&1 || true
  fi
fi
exit 0
PRERM

cat > "$stage/DEBIAN/postrm" <<'POSTRM'
#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
set -e
if [ "$1" = "remove" ] || [ "$1" = "purge" ]; then
  if command -v systemctl >/dev/null 2>&1; then
    systemctl daemon-reload >/dev/null 2>&1 || true
  fi
  if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications >/dev/null 2>&1 || true
  fi
fi
exit 0
POSTRM
chmod 0755 "$stage/DEBIAN/postinst" "$stage/DEBIAN/prerm" "$stage/DEBIAN/postrm"
chmod 0644 "$stage/DEBIAN/control"

mkdir -p "$out"
name="${package}_${version}_${arch}.deb"
# A Python builder writes the same ar archive as dpkg-deb, so this works on a
# Fedora or Arch maintainer machine too. dpkg-deb is used when present because
# it also validates the result.
if command -v dpkg-deb >/dev/null 2>&1; then
  dpkg-deb --root-owner-group --build "$stage" "$out/$name" >/dev/null || {
    echo "dpkg-deb rejected the package; falling back to the built-in builder" >&2
    python3 -I "$(dirname "$0")/deb.py" "$stage" "$out/$name" >/dev/null
  }
else
  python3 -I "$(dirname "$0")/deb.py" "$stage" "$out/$name" >/dev/null
fi
echo "$out/$name"

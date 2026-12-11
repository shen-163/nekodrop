#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
#
# Build a portable AppImage: one file, no install, no root.
#
#   linux/packaging/build-appimage.sh
#   ./nekodrop-2.9.8-x86_64.AppImage doctor
#
# This is the install kind the request was really about: the client, the
# patched engine and OWL all live inside the image; settings and received
# files stay in the user's XDG directories, so a newer image keeps them.
#
# OWL still needs CAP_NET_ADMIN to take the card, and an AppImage cannot grant
# that. Two ways, both supported:
#   * `sudo ./nekodrop-*.AppImage run`   (straightforward)
#   * the .deb/.rpm's nekodrop-owl.service, if it is installed
# The image detects the service and uses it, so the rootless path works when
# the package is present and with sudo when it is not.
set -eu
repo=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
version=${VERSION:-2.9.8}
arch=${ARCH:-x86_64}
out=${OUT:-"$repo/build/packages"}
appdir="$repo/build/appimage/NekoDrop.AppDir"

owl="$repo/build/owl/owl"
engine="$repo/linux/airdrop"
if [ ! -x "$owl" ]; then echo "owl is not built; run linux/scripts/build-owl.sh" >&2; exit 1; fi
if [ ! -f "$engine/engine.py" ]; then echo "engine is not staged; run linux/scripts/stage-engine.sh" >&2; exit 1; fi

rm -rf "$appdir"
mkdir -p "$appdir/usr/bin" \
         "$appdir/usr/lib/nekodrop/python" \
         "$appdir/usr/libexec/nekodrop" \
         "$appdir/usr/share/nekodrop/airdrop" \
         "$appdir/usr/share/applications" \
         "$appdir/usr/share/icons/hicolor/scalable/apps"

install -m 0755 "$repo/linux/bin/nekodrop" "$appdir/usr/bin/nekodrop"
install -m 0755 "$repo/linux/bin/nekodrop-beacon" "$appdir/usr/bin/nekodrop-beacon"
mkdir -p "$appdir/usr/lib/nekodrop/python/nekodrop"
cp -a "$repo/linux/nekodrop/." "$appdir/usr/lib/nekodrop/python/nekodrop/"
find "$appdir/usr/lib/nekodrop/python" -name '__pycache__' -prune -exec rm -rf {} +
install -m 0755 "$owl" "$appdir/usr/libexec/nekodrop/owl"
cp -a "$engine"/. "$appdir/usr/share/nekodrop/airdrop/"
rm -rf "$appdir/usr/share/nekodrop/airdrop/tests" \
       "$appdir/usr/share/nekodrop/airdrop/__pycache__"

install -m 0644 "$repo/linux/packaging/desktop/nekodrop.desktop" \
  "$appdir/usr/share/applications/nekodrop.desktop"
install -m 0644 "$repo/linux/packaging/desktop/nekodrop-send.desktop" \
  "$appdir/usr/share/applications/nekodrop-send.desktop"
ln -sf nekodrop.desktop "$appdir/nekodrop.desktop"

# AppRun: AppImage's entry point. It tells the client the prefix is $APPDIR,
# which is how paths.py finds the packaged engine and OWL.
cat > "$appdir/AppRun" <<'APPRUN'
#!/bin/sh
here=$(dirname "$(readlink -f "$0")")
export APPDIR="$here"
export NEKODROP_PREFIX="${NEKODROP_PREFIX:-$here}"
export PATH="$here/usr/bin:$PATH"
exec "$here/usr/bin/nekodrop" "$@"
APPRUN
chmod 0755 "$appdir/AppRun"

# A minimal icon: the same cat mark the Windows build ships, as SVG.
if [ -f "$repo/app/assets/cat-mark.svg" ]; then
  install -m 0644 "$repo/app/assets/cat-mark.svg" \
    "$appdir/usr/share/icons/hicolor/scalable/apps/nekodrop.svg"
  ln -sf usr/share/icons/hicolor/scalable/apps/nekodrop.svg "$appdir/nekodrop.svg"
fi

mkdir -p "$out"
target="$out/nekodrop-${version}-${arch}.AppImage"
# appimagetool is the only external piece; it is a single static binary and is
# not needed to run the image, only to build it.
if command -v appimagetool >/dev/null 2>&1; then
  ARCH=$arch appimagetool --no-appstream "$appdir" "$target" >/dev/null
  chmod +x "$target"
  echo "$target"
  exit 0
fi

# Without appimagetool, still produce something runnable: a self-extracting
# script. It is not a real AppImage (no FUSE mount, no desktop integration),
# but `./nekodrop-*.run doctor` works on any machine with /bin/sh, which is
# what a user without appimagetool needs.
target="$out/nekodrop-${version}-${arch}.run"
payload=$(mktemp)
tar --create --gzip --file "$payload" -C "$appdir" .
cat > "$target" <<'HEADER'
#!/bin/sh
# nekodrop self-extracting bundle (built without appimagetool).
set -eu
here=$(dirname "$(readlink -f "$0")")
target="${NEKODROP_EXTRACT:-${XDG_CACHE_HOME:-$HOME/.cache}/nekodrop/bundle-2.9.8}"
if [ ! -x "$target/AppRun" ]; then
  mkdir -p "$target"
  line=$(awk '/^__PAYLOAD__$/ { print NR + 1; exit }' "$0")
  tail -n +"$line" "$0" | tar --extract --gzip --file - --directory "$target"
fi
exec "$target/AppRun" "$@"
exit 1
__PAYLOAD__
HEADER
cat "$payload" >> "$target"
chmod +x "$target"
rm -f "$payload"
echo "$target"

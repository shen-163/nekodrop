#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build a Debian package from a staged tree, with the standard library only.

`dpkg-deb` is the obvious tool, but a package should be buildable by a
maintainer on any distribution (and by CI on a runner that is not Debian), so
this writes the same format directly: an `ar` archive of

    debian-binary     "2.0\n"
    control.tar.gz    control, md5sums, maintainer scripts
    data.tar.gz       the filesystem tree

The result installs with `dpkg -i` / `apt install ./file.deb`. Deterministic:
entries are sorted, mtimes are pinned to SOURCE_DATE_EPOCH (or the newest
source file), and ownership is root:root.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import os
import sys
import tarfile
import time
from pathlib import Path


def _ar_member(name: str, data: bytes, mtime: int) -> bytes:
    header = "{:<16}{:<12}{:<6}{:<6}{:<8}{:<10}`\n".format(
        name, mtime, 0, 0, "100644", len(data))
    payload = data
    if len(payload) % 2:
        payload += b"\n"
    return header.encode("ascii") + payload


def _tar_gz(root: Path, entries: list[tuple[Path, str]], mtime: int) -> bytes:
    """One .tar.gz of `entries`, paths relative to `root`."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.GNU_FORMAT) as archive:
        for path, arcname in entries:
            info = tarfile.TarInfo(arcname)
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            info.mtime = mtime
            if path.is_dir():
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                archive.addfile(info)
            elif path.is_symlink():
                info.type = tarfile.SYMTYPE
                info.linkname = os.readlink(path)
                info.mode = 0o777
                archive.addfile(info)
            else:
                stat = path.stat()
                info.mode = stat.st_mode & 0o7777
                info.size = stat.st_size
                with open(path, "rb") as handle:
                    archive.addfile(info, handle)
    return gzip.compress(raw.getvalue(), mtime=mtime, compresslevel=9)


def _walk(root: Path) -> list[tuple[Path, str]]:
    """The payload tree, excluding DEBIAN/ (that belongs to control.tar.gz)."""
    entries: list[tuple[Path, str]] = []
    for directory, dirnames, filenames in os.walk(root):
        dirnames.sort()
        filenames.sort()
        base = Path(directory)
        if base == root and "DEBIAN" in dirnames:
            dirnames.remove("DEBIAN")
        for name in dirnames:
            path = base / name
            entries.append((path, "./" + str(path.relative_to(root))))
        for name in filenames:
            path = base / name
            entries.append((path, "./" + str(path.relative_to(root))))
    return entries


def _md5sums(root: Path) -> bytes:
    lines = []
    for path, arcname in _walk(root):
        if not path.is_file() or path.is_symlink():
            continue
        digest = hashlib.md5(path.read_bytes(), usedforsecurity=False).hexdigest()
        lines.append(f"{digest}  {arcname.removeprefix('./')}\n")
    return "".join(sorted(lines)).encode("utf-8")


def build(stage: Path, output: Path, mtime: int | None = None) -> Path:
    """Turn a staged tree (with DEBIAN/) into a .deb at `output`."""
    stage = stage.resolve()
    control_dir = stage / "DEBIAN"
    if not (control_dir / "control").is_file():
        raise SystemExit(f"{stage}: no DEBIAN/control")
    if mtime is None:
        mtime = int(os.environ.get("SOURCE_DATE_EPOCH")
                    or max(p.stat().st_mtime for p in stage.rglob("*") if p.is_file())
                    or time.time())

    data = _tar_gz(stage, _walk(stage), mtime)

    control_entries: list[tuple[Path, str]] = [(control_dir / "control", "./control")]
    sums = _md5sums(stage)
    md5_tmp = None
    if sums:
        md5_tmp = control_dir / "md5sums"
        md5_tmp.write_bytes(sums)
        control_entries.append((md5_tmp, "./md5sums"))
    for name in ("postinst", "preinst", "prerm", "postrm", "conffiles"):
        script = control_dir / name
        if script.is_file():
            control_entries.append((script, f"./{name}"))
    control_entries.sort(key=lambda item: item[1])
    try:
        control = _tar_gz(stage, control_entries, mtime)
    finally:
        if md5_tmp is not None:
            md5_tmp.unlink(missing_ok=True)

    output.parent.mkdir(parents=True, exist_ok=True)
    with open(output, "wb") as handle:
        handle.write(b"!<arch>\n")
        handle.write(_ar_member("debian-binary", b"2.0\n", mtime))
        handle.write(_ar_member("control.tar.gz", control, mtime))
        handle.write(_ar_member("data.tar.gz", data, mtime))
        # dpkg tolerates a trailing newline; the ar spec pads to even length.
        if handle.tell() % 2:
            handle.write(b"\n")
    return output


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: deb.py <staged tree> <output.deb>", file=sys.stderr)
        return 2
    path = build(Path(argv[1]), Path(argv[2]))
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

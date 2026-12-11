# SPDX-License-Identifier: GPL-2.0-only
"""Where nekodrop keeps its code, data and state — on every install kind.

The Windows build can assume ``%ProgramFiles%`` and ``%LocalAppData%``. A Linux
port cannot: the same tree has to work when it is

* run straight from a git checkout, never installed;
* pip-installed into a virtualenv, into ``~/.local`` or into ``/usr`` by the
  distribution;
* unpacked from a ``.deb``/``.rpm`` (files under ``/usr/lib`` and
  ``/usr/share``, not beside the script);
* frozen into one directory by PyInstaller, or squashfs-ed into an AppImage;
* run by a user who wants everything under one directory (``NEKODROP_HOME``).

So every location is resolved once, in this module, and nothing else in the
program calls ``os.path.expanduser`` or hard-codes ``/usr``. Each directory also
has an environment override, which is what the tests and the portable bundle
use.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

PROGRAM = "nekodrop"

#: Directories that hold the staged AirDrop engine and the AWDL daemon, most
#: specific first. ``airdrop/engine.py`` is the only file that has to exist.
ENGINE_SUBDIR = "airdrop"
ENGINE_ENTRY = "engine.py"


def _env_path(name: str) -> Path | None:
    """An absolute path from the environment, or None.

    An empty string is None (shells export FOO= to mean "unset"), and a
    relative value is None too: every override is interpreted from a process
    whose working directory is not the user's, so a relative one would mean a
    different directory in a unit file than in a terminal.
    """
    value = os.environ.get(name, "").strip()
    if not value:
        return None
    path = Path(value).expanduser()
    return path if path.is_absolute() else None


def _xdg(name: str, fallback: Path) -> Path:
    # XDG says relative paths are invalid; treat them as unset.
    value = os.environ.get(name, "").strip()
    if not value:
        return fallback
    candidate = Path(value).expanduser()
    return candidate if candidate.is_absolute() else fallback


def _home() -> Path:
    return Path(os.environ.get("HOME") or Path.home())


# --------------------------------------------------------------------------
# Layout detection
# --------------------------------------------------------------------------

def _source_root() -> Path | None:
    """The repository root, when this file sits in a git checkout.

    ``linux/nekodrop/paths.py`` -> repo root is two levels above ``linux``.
    The marker is ``linux/`` plus either a ``.git`` entry or the Windows
    ``app/client`` tree, so a source tarball without ``.git`` still counts.
    """
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "linux" / PROGRAM).is_dir() and (
            (parent / ".git").exists() or (parent / "app" / "client").is_dir()
        ):
            return parent
    return None


def _frozen_root() -> Path | None:
    """PyInstaller / cx_Freeze / Nuitka one-directory bundle."""
    if not getattr(sys, "frozen", False):
        return None
    return Path(sys.executable).resolve().parent


def _installed_prefixes() -> list[Path]:
    """Candidate ``libexec`` directories for a normal install, best first.

    ``sys.prefix`` is ``/usr`` for a distribution package and
    ``~/.local``/``<venv>`` for a user or pip install, so this covers all
    three without asking which package manager was used.
    """
    seen: list[Path] = []
    for prefix in (Path(sys.prefix), Path(sys.base_prefix)):
        for candidate in (
            prefix / "lib" / PROGRAM,
            prefix / "libexec" / PROGRAM,
            prefix / "lib" / "x86_64-linux-gnu" / PROGRAM,
        ):
            if candidate not in seen:
                seen.append(candidate)
    # A script in /usr/bin, run by a Python from elsewhere (e.g. /usr/bin/python3
    # while sys.prefix is /usr), still looks here.
    for candidate in (Path("/usr/lib") / PROGRAM, Path("/usr/libexec") / PROGRAM):
        if candidate not in seen:
            seen.append(candidate)
    return seen


def _data_dirs() -> list[Path]:
    """Read-only program data: engine, icons, locales, desktop files."""
    dirs: list[Path] = []
    for prefix in (Path(sys.prefix), Path(sys.base_prefix), Path("/usr"), Path("/usr/local")):
        for candidate in (prefix / "share" / PROGRAM, prefix / "lib" / PROGRAM / "share"):
            if candidate not in dirs:
                dirs.append(candidate)
    return dirs


def _launcher_prefix() -> Path | None:
    """The prefix the launcher saw, set as NEKODROP_PREFIX.

    This is what makes a ``.deb`` installed under ``/usr``, or an AppImage
    mounted at ``/tmp/.mount_...``, resolve the same way in tests and in real
    life: the launcher works out where its own tree is, and paths.py trusts it
    over ``sys.prefix`` (the interpreter's, which may be anything).
    """
    return _env_path("NEKODROP_PREFIX")


def _portable() -> Path | None:
    """``NEKODROP_HOME``: one directory holding everything (portable bundle,
    AppImage, ``install.sh --prefix ~/apps/nekodrop``, tests)."""
    return _env_path("NEKODROP_HOME")


# --------------------------------------------------------------------------
# The layout
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Layout:
    """Every directory nekodrop uses, decided once at start-up.

    ``kind`` is informational (it is printed by ``nekodrop doctor``) and is one
    of ``portable``, ``frozen``, ``source``, ``installed`` or ``pip``.
    """

    kind: str
    root: Path
    engine_dir: Path | None
    libexec: Path
    share: Path
    bin: Path
    config: Path
    state: Path
    cache: Path
    runtime: Path
    downloads: Path

    def engine_dirs(self) -> list[Path]:
        """Where ``airdrop/engine.py`` may be, most specific first."""
        candidates = [
            self.engine_dir,
            self.libexec / ENGINE_SUBDIR,
            self.share / ENGINE_SUBDIR,
            # An AppImage holds /usr inside $APPDIR; NEKODROP_HOME points at
            # the mount point, so the packaged tree is one level down.
            self.root / "usr" / "lib" / PROGRAM / ENGINE_SUBDIR,
            self.root / "usr" / "share" / PROGRAM / ENGINE_SUBDIR,
            self.root / "third_party" / "winawdl" / ENGINE_SUBDIR,
            self.root / "build" / ENGINE_SUBDIR,
            # A staged Windows layout, handy while porting side by side.
            self.root / "build" / "stage" / ENGINE_SUBDIR,
        ]
        return [c for c in candidates if c is not None]

    def engine(self) -> Path | None:
        for directory in self.engine_dirs():
            entry = directory / ENGINE_ENTRY
            if entry.is_file():
                return entry
        return None

    def description(self) -> dict[str, str]:
        return {
            "kind": self.kind,
            "root": str(self.root),
            "libexec": str(self.libexec),
            "share": str(self.share),
            "bin": str(self.bin),
            "config": str(self.config),
            "state": str(self.state),
            "cache": str(self.cache),
            "runtime": str(self.runtime),
            "downloads": str(self.downloads),
            "engine": str(self.engine() or ""),
        }


def _user_dirs() -> dict[str, Path]:
    home = _home()
    config = _xdg("XDG_CONFIG_HOME", home / ".config") / PROGRAM
    state = _xdg("XDG_STATE_HOME", home / ".local" / "state") / PROGRAM
    cache = _xdg("XDG_CACHE_HOME", home / ".cache") / PROGRAM
    runtime_base = _xdg("XDG_RUNTIME_DIR", Path("/run/user") / str(os.getuid())
                        if hasattr(os, "getuid") else Path("/tmp"))
    data = _xdg("XDG_DATA_HOME", home / ".local" / "share") / PROGRAM
    downloads = _xdg("XDG_DOWNLOAD_DIR", home / "Downloads")
    return {
        "config": config,
        "state": state,
        "cache": cache,
        "runtime": runtime_base / PROGRAM,
        "data": data,
        "downloads": downloads,
    }


def user_config_path(name: str = "settings.json") -> Path:
    """A user file, resolved without building the whole layout."""
    return _user_dirs()["config"] / name


def resolve() -> Layout:
    """Decide every directory. Pure: no directory is created here."""
    users = _user_dirs()
    home = _home()

    def make(kind: str, root: Path, libexec: Path, share: Path, bin_dir: Path) -> Layout:
        return Layout(
            kind=kind,
            root=root,
            engine_dir=_env_path("NEKODROP_ENGINE_DIR"),
            libexec=_env_path("NEKODROP_LIBEXEC") or libexec,
            share=_env_path("NEKODROP_SHARE") or share,
            bin=bin_dir,
            config=_env_path("NEKODROP_CONFIG") or users["config"],
            state=_env_path("NEKODROP_STATE") or users["state"],
            cache=_env_path("NEKODROP_CACHE") or users["cache"],
            runtime=_env_path("NEKODROP_RUNTIME") or users["runtime"],
            downloads=_env_path("NEKODROP_DOWNLOADS") or users["downloads"],
        )

    portable = _portable()
    if portable is not None:
        return make("portable", portable, portable, portable,
                    portable / "bin")

    frozen = _frozen_root()
    if frozen is not None:
        return make("frozen", frozen, frozen, frozen, frozen)

    # A checkout is decided by its own markers, before the launcher's prefix:
    # the launcher sets NEKODROP_PREFIX to the repository root for a checkout
    # too, and the repository root has no /usr and no lib/nekodrop, so letting
    # the prefix decide first would make a checkout look like a broken install.
    source = _source_root()
    if source is not None:
        # A checkout wins over a stale system copy: running ./linux/... must
        # use the code next to it, not /usr/lib from an older package.
        return make("source", source, source / "linux", source / "linux",
                    source / "linux" / "bin")

    # The launcher's own answer: a packaged tree has no checkout to find, and
    # only the launcher knows where it was installed.
    launcher = _launcher_prefix()
    if launcher is not None:
        if (launcher / "usr").is_dir():
            # deb/rpm/AppImage/portable: /usr/bin, /usr/lib, /usr/share.
            return make("installed", launcher,
                        launcher / "usr" / "lib" / PROGRAM,
                        launcher / "usr" / "share" / PROGRAM,
                        launcher / "usr" / "bin")
        return make("installed", launcher,
                    launcher / "lib" / PROGRAM,
                    launcher / "share" / PROGRAM,
                    launcher / "bin")

    prefixes = _installed_prefixes()
    # A virtualenv (pipx, pip install into a venv) has pyvenv.cfg; a
    # distribution package does not. Only the label differs, so a package
    # manager that moves files around still lands on `installed`.
    is_venv = (Path(sys.prefix) / "pyvenv.cfg").is_file()
    kind = "pip" if is_venv else "installed"
    libexec = prefixes[0] if prefixes else Path("/usr/lib") / PROGRAM
    share = next((d for d in _data_dirs() if d.is_dir()), Path("/usr/share") / PROGRAM)
    script = Path(sys.argv[0]).resolve() if sys.argv and sys.argv[0] else Path("/usr/bin") / PROGRAM
    bin_dir = script.parent if script.parent != Path("/") else Path("/usr/bin")
    return make(kind, libexec.parent.parent, libexec, share, bin_dir)


def ensure_dirs(layout: Layout | None = None) -> Layout:
    """Create the per-user directories, never the read-only ones."""
    layout = layout or resolve()
    for directory in (layout.config, layout.state, layout.cache, layout.runtime,
                      layout.downloads):
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if layout.kind == "portable":
        (layout.root / "bin").mkdir(parents=True, exist_ok=True)
    return layout


def find_python() -> str:
    """The interpreter to run the engine with.

    An installed package is run by the system Python (or the venv's own); a
    frozen bundle may not carry one, so the search falls back through
    ``python3``. The Windows build ships an embeddable Python; on Linux the
    distribution's is the right one, and requiring a private copy would make
    the "no install" mode impossible.
    """
    override = os.environ.get("NEKODROP_PYTHON")
    if override:
        return override
    # Inside a virtualenv sys.executable is that venv's Python: right for a pip
    # install, and it still works from a checkout (the engine only needs the
    # standard library and OpenSSL).
    if sys.executable and Path(sys.executable).is_file():
        return sys.executable
    import shutil

    for name in ("python3", "python"):
        found = shutil.which(name)
        if found:
            return found
    raise RuntimeError("no Python 3 interpreter found to run the AirDrop engine")


def appimage_root() -> Path | None:
    """The mount point of an AppImage, when running from one."""
    value = os.environ.get("APPDIR", "").strip()
    return Path(value) if value else None

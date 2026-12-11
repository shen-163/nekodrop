# SPDX-License-Identifier: GPL-2.0-only
"""Every install kind must resolve to a working layout.

These tests do not import the GUI or touch the network: they set the same
environment variables an installed copy sees and check that the program finds
its engine, its state and its downloads. The matrix is the point — a port that
only works from a git checkout is not portable.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nekodrop import paths


class LayoutTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.addCleanup(self.temporary.cleanup)

    def clean_env(self, **values):
        environment = {k: v for k, v in os.environ.items()
                       if not k.startswith(("NEKODROP_", "XDG_"))}
        environment.update(values)
        return mock.patch.dict(os.environ, environment, clear=True)

    def test_portable_home_wins(self):
        with self.clean_env(NEKODROP_HOME=str(self.root)):
            layout = paths.resolve()
        self.assertEqual(layout.kind, "portable")
        self.assertEqual(layout.root, self.root)
        self.assertEqual(layout.libexec, self.root)
        self.assertIn(self.root / "airdrop", layout.engine_dirs())

    def test_portable_engine_is_found(self):
        with self.clean_env(NEKODROP_HOME=str(self.root)):
            directory = self.root / "airdrop"
            directory.mkdir()
            (directory / "engine.py").write_text("# engine\n")
            layout = paths.resolve()
        self.assertEqual(layout.engine(), directory / "engine.py")

    def test_source_checkout_is_recognised(self):
        # This test file lives in the checkout, so the real layout is "source".
        with self.clean_env():
            layout = paths.resolve()
        self.assertEqual(layout.kind, "source")
        self.assertTrue((layout.root / "linux").is_dir())

    def test_xdg_directories_are_respected(self):
        values = {
            "XDG_CONFIG_HOME": str(self.root / "cfg"),
            "XDG_STATE_HOME": str(self.root / "state"),
            "XDG_CACHE_HOME": str(self.root / "cache"),
            "XDG_RUNTIME_DIR": str(self.root / "run"),
            "XDG_DOWNLOAD_DIR": str(self.root / "dl"),
        }
        with self.clean_env(**values):
            layout = paths.resolve()
        self.assertEqual(layout.config, self.root / "cfg" / "nekodrop")
        self.assertEqual(layout.state, self.root / "state" / "nekodrop")
        self.assertEqual(layout.cache, self.root / "cache" / "nekodrop")
        self.assertEqual(layout.runtime, self.root / "run" / "nekodrop")
        self.assertEqual(layout.downloads, self.root / "dl")

    def test_relative_xdg_paths_are_ignored(self):
        with self.clean_env(XDG_CONFIG_HOME="relative/dir", HOME=str(self.root)):
            layout = paths.resolve()
        self.assertTrue(layout.config.is_absolute())
        self.assertEqual(layout.config, self.root / ".config" / "nekodrop")

    def test_explicit_overrides_win(self):
        values = {
            "NEKODROP_CONFIG": str(self.root / "my-config"),
            "NEKODROP_ENGINE_DIR": str(self.root / "engine"),
            "NEKODROP_STATE": str(self.root / "my-state"),
        }
        with self.clean_env(**values):
            layout = paths.resolve()
        self.assertEqual(layout.config, self.root / "my-config")
        self.assertEqual(layout.state, self.root / "my-state")
        self.assertEqual(layout.engine_dirs()[0], self.root / "engine")

    def test_ensure_dirs_creates_only_user_directories(self):
        values = {
            "NEKODROP_HOME": str(self.root),
            "XDG_CONFIG_HOME": str(self.root / "cfg"),
            "XDG_STATE_HOME": str(self.root / "state"),
            "XDG_CACHE_HOME": str(self.root / "cache"),
            "XDG_RUNTIME_DIR": str(self.root / "run"),
            "XDG_DOWNLOAD_DIR": str(self.root / "dl"),
        }
        with self.clean_env(**values):
            layout = paths.ensure_dirs(paths.resolve())
        for directory in (layout.config, layout.state, layout.cache,
                          layout.runtime, layout.downloads):
            self.assertTrue(directory.is_dir(), directory)
        self.assertEqual(layout.config.stat().st_mode & 0o777, 0o700)

    def test_frozen_bundle_uses_its_own_directory(self):
        with self.clean_env(NEKODROP_HOME=""):
            with mock.patch.object(paths.sys, "frozen", True, create=True), \
                 mock.patch.object(paths.sys, "executable", str(self.root / "nekodrop")):
                layout = paths.resolve()
        self.assertEqual(layout.kind, "frozen")
        self.assertEqual(layout.root, self.root)
        self.assertEqual(layout.libexec, self.root)


class InstallMatrixTest(unittest.TestCase):
    """The same tree, seen as each install kind, must find the engine."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def clean_env(self, **values):
        environment = {k: v for k, v in os.environ.items()
                       if not k.startswith("NEKODROP_")}
        environment.update(values)
        return mock.patch.dict(os.environ, environment, clear=True)

    def make_engine(self, directory: Path) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        entry = directory / "engine.py"
        entry.write_text("# engine\n")
        return entry

    def test_pip_install_layout(self):
        # A pip install that staged its data under share/nekodrop/airdrop, with
        # a venv prefix.  (A running source checkout legitimately wins over an
        # installed copy, so the checkout marker is hidden for this test.)
        venv = self.root / "venv"
        (venv).mkdir()
        (venv / "pyvenv.cfg").write_text("home = /usr/bin\n")
        entry = self.make_engine(venv / "share" / "nekodrop" / "airdrop")
        with self.clean_env():
            with mock.patch.object(paths, "_source_root", return_value=None), \
                 mock.patch.object(paths.sys, "prefix", str(venv)), \
                 mock.patch.object(paths.sys, "base_prefix", "/usr"), \
                 mock.patch.object(paths.sys, "argv", [str(venv / "bin" / "nekodrop")]):
                layout = paths.resolve()
                self.assertEqual(layout.kind, "pip")
                self.assertEqual(layout.engine(), entry)

    def test_deb_layout(self):
        # A .deb: /usr/bin/nekodrop -> engine under /usr/lib/nekodrop/airdrop.
        prefix = self.root / "usr"
        entry = self.make_engine(prefix / "lib" / "nekodrop" / "airdrop")
        with self.clean_env():
            with mock.patch.object(paths, "_source_root", return_value=None), \
                 mock.patch.object(paths.sys, "prefix", str(prefix)), \
                 mock.patch.object(paths.sys, "base_prefix", str(prefix)), \
                 mock.patch.object(paths.sys, "argv", [str(prefix / "bin" / "nekodrop")]):
                layout = paths.resolve()
                self.assertEqual(layout.kind, "installed")
                self.assertEqual(layout.engine(), entry)

    def test_appimage_layout(self):
        entry = self.make_engine(self.root / "usr" / "lib" / "nekodrop" / "airdrop")
        with self.clean_env(NEKODROP_HOME=str(self.root), APPDIR=str(self.root)):
            layout = paths.resolve()
        # An AppImage sets APPDIR and the launcher exports NEKODROP_HOME to it.
        self.assertEqual(layout.kind, "portable")
        self.assertEqual(layout.engine(), entry)


if __name__ == "__main__":
    unittest.main()

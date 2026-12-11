# SPDX-License-Identifier: GPL-2.0-only
"""One tree, six install kinds: the program must find its pieces in all of them.

This is the test that encodes the request: "it must work without installing,
and the code must keep working however it is installed". Each case builds the
directory shape that install kind really produces and asserts that the engine
and OWL resolve, without touching the network or the radio.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nekodrop import awdl, engine, paths


def make_tree(root: Path, *, layout: str) -> tuple[Path, Path]:
    """Create the files a real install of this kind would have."""
    if layout == "portable":            # NEKODROP_HOME=bundle, everything flat
        engine_dir = root / "airdrop"
        owl = root / "owl"
    elif layout == "deb":               # /usr/bin + /usr/lib + /usr/libexec
        engine_dir = root / "usr" / "share" / "nekodrop" / "airdrop"
        owl = root / "usr" / "libexec" / "nekodrop" / "owl"
    elif layout == "appimage":          # $APPDIR/usr/... , NEKODROP_PREFIX=$APPDIR
        engine_dir = root / "usr" / "share" / "nekodrop" / "airdrop"
        owl = root / "usr" / "libexec" / "nekodrop" / "owl"
    elif layout == "pip":               # <venv>/lib/nekodrop + share/
        engine_dir = root / "share" / "nekodrop" / "airdrop"
        owl = root / "lib" / "nekodrop" / "owl"
    else:
        raise AssertionError(layout)
    engine_dir.mkdir(parents=True)
    (engine_dir / "engine.py").write_text("# engine\n")
    owl.parent.mkdir(parents=True, exist_ok=True)
    owl.write_text("#!/bin/sh\nexit 0\n")
    owl.chmod(0o755)
    return engine_dir / "engine.py", owl


class InstallMatrixTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def env(self, **values):
        clean = {k: v for k, v in os.environ.items() if not k.startswith("NEKODROP_")}
        clean.update(values)
        return mock.patch.dict(os.environ, clean, clear=True)

    def test_portable_bundle(self):
        entry, owl = make_tree(self.root, layout="portable")
        with self.env(NEKODROP_HOME=str(self.root)):
            layout = paths.resolve()
            self.assertEqual(layout.kind, "portable")
            self.assertEqual(layout.engine(), entry)
            self.assertEqual(awdl.Awdl(layout=layout).resolve(), str(owl))

    def test_deb_prefix(self):
        entry, owl = make_tree(self.root, layout="deb")
        with self.env(NEKODROP_PREFIX=str(self.root)), \
             mock.patch.object(paths, "_source_root", return_value=None):
            layout = paths.resolve()
            self.assertEqual(layout.kind, "installed")
            self.assertEqual(layout.engine(), entry)
            self.assertEqual(awdl.Awdl(layout=layout).resolve(), str(owl))

    def test_appimage_appdir(self):
        entry, owl = make_tree(self.root, layout="appimage")
        with self.env(NEKODROP_PREFIX=str(self.root), APPDIR=str(self.root)), \
             mock.patch.object(paths, "_source_root", return_value=None):
            layout = paths.resolve()
            self.assertEqual(layout.engine(), entry)
            self.assertEqual(awdl.Awdl(layout=layout).resolve(), str(owl))

    def test_pip_prefix(self):
        entry, owl = make_tree(self.root, layout="pip")
        with self.env(NEKODROP_PREFIX=str(self.root)), \
             mock.patch.object(paths, "_source_root", return_value=None):
            layout = paths.resolve()
            # No usr/lib, so this falls through to the pip shape below it.
            self.assertEqual(layout.engine(), entry)
            self.assertEqual(awdl.Awdl(layout=layout).resolve(), str(owl))

    def test_an_empty_override_means_unset(self):
        # A unit file or a shell that exports FOO= must not turn the layout
        # into "the current directory".
        with self.env(NEKODROP_HOME="", NEKODROP_CONFIG="", NEKODROP_ENGINE_DIR=""):
            layout = paths.resolve()
        self.assertNotEqual(layout.kind, "portable")
        self.assertTrue(layout.config.is_absolute())

    def test_a_relative_override_is_refused(self):
        with self.env(NEKODROP_HOME="relative/bundle"):
            layout = paths.resolve()
        self.assertNotEqual(layout.kind, "portable")

    def test_a_checkout_is_not_mistaken_for_an_install(self):
        # The launcher sets NEKODROP_PREFIX to the repository root for a
        # checkout too. The repository root has no /usr and no lib/nekodrop,
        # so deciding by the prefix first would report "installed" and then
        # fail to find the engine that is right there under linux/.
        entry, _owl = make_tree(self.root, layout="portable")
        (self.root / "linux").mkdir(exist_ok=True)
        (self.root / "app").mkdir(exist_ok=True)
        (self.root / "app" / "client").mkdir(exist_ok=True)
        fake_package = self.root / "linux" / "nekodrop"
        fake_package.mkdir(exist_ok=True)
        (fake_package / "__init__.py").write_text("")
        with self.env(NEKODROP_PREFIX=str(self.root)):
            with mock.patch.object(paths, "_source_root", return_value=self.root):
                layout = paths.resolve()
        self.assertEqual(layout.kind, "source")
        self.assertEqual(layout.libexec, self.root / "linux")

    def test_a_missing_owl_says_where_it_looked(self):
        with self.env(NEKODROP_HOME=str(self.root)):
            resolved = awdl.Awdl(layout=paths.resolve()).resolve()
        # Either a real system OWL (PATH) or None, never a wrong path.
        if resolved is not None:
            self.assertTrue(Path(resolved).is_file())


if __name__ == "__main__":
    unittest.main()

# SPDX-License-Identifier: GPL-2.0-only
"""Run the real launcher against real directory shapes.

The other layout tests call paths.resolve() directly; this one starts
`linux/bin/nekodrop` as a program, because that is where the last bug was:
the resolver was right, but the launcher looked for the package one directory
too deep (/usr/bin/lib/... instead of /usr/lib/...). CI caught it only when the
.deb was actually installed, so it is pinned here.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "bin" / "nekodrop"
PACKAGE = ROOT / "nekodrop"


def run_launcher(executable: Path, *arguments: str, env_extra=None) -> subprocess.CompletedProcess:
    environment = {k: v for k, v in os.environ.items()
                   if not k.startswith(("NEKODROP_", "APPDIR"))}
    environment.update(env_extra or {})
    return subprocess.run([sys.executable, str(executable), *arguments],
                          capture_output=True, text=True, env=environment, timeout=60)


class LauncherTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def install_prefix(self, prefix: Path) -> Path:
        """The layout `build-deb.sh` stages, and the layout a .deb installs."""
        (prefix / "bin").mkdir(parents=True)
        package = prefix / "lib" / "nekodrop" / "python" / "nekodrop"
        package.mkdir(parents=True)
        for source in PACKAGE.glob("*.py"):
            shutil.copy2(source, package / source.name)
        engine = prefix / "share" / "nekodrop" / "airdrop"
        engine.mkdir(parents=True)
        (engine / "engine.py").write_text("# engine\n")
        executable = prefix / "bin" / "nekodrop"
        shutil.copy2(LAUNCHER, executable)
        executable.chmod(0o755)
        return executable

    def test_a_package_install_finds_its_package_and_engine(self):
        # This is the exact failure CI saw: /usr/bin/nekodrop could not import
        # nekodrop, because the package lives in /usr/lib, not /usr/bin/lib.
        executable = self.install_prefix(self.root / "usr")
        done = run_launcher(executable, "paths")
        self.assertEqual(done.returncode, 0, done.stderr)
        lines = dict(line.split(None, 1) for line in done.stdout.splitlines() if " " in line)
        self.assertEqual(lines["kind"], "installed")
        self.assertEqual(Path(lines["root"]), self.root / "usr")
        self.assertEqual(Path(lines["engine"]),
                         self.root / "usr" / "share" / "nekodrop" / "airdrop" / "engine.py")

    def test_a_flattened_package_still_runs(self):
        # A package built before the layout was fixed put the modules directly
        # in .../python/ instead of .../python/nekodrop/. It must still run,
        # without writing into /usr.
        executable = self.install_prefix(self.root / "usr")
        package = self.root / "usr" / "lib" / "nekodrop" / "python" / "nekodrop"
        flat = package.parent
        for entry in package.iterdir():
            shutil.move(str(entry), str(flat / entry.name))
        package.rmdir()
        done = run_launcher(executable, "paths")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("kind       installed", done.stdout)

    def test_the_installed_tree_keeps_the_package_directory(self):
        # The regression test for the packaging bug: a .deb must ship
        # usr/lib/nekodrop/python/nekodrop/, not flatten it into python/.
        script = (ROOT / "packaging" / "build-deb.sh").read_text()
        self.assertIn('python/nekodrop"', script)
        self.assertIn('cp -a "$repo/linux/nekodrop/."', script)

    def test_the_package_install_can_run_doctor(self):
        executable = self.install_prefix(self.root / "usr")
        done = run_launcher(executable, "doctor")
        self.assertIn("AirDrop engine", done.stdout)
        self.assertIn("engine.py", done.stdout)

    def test_a_checkout_launcher_finds_the_package_beside_it(self):
        done = run_launcher(LAUNCHER, "paths")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("kind       source", done.stdout)

    def test_an_appimage_layout_works_from_appdir(self):
        appdir = self.root / "AppDir"
        executable = self.install_prefix(appdir / "usr")
        done = run_launcher(executable, "paths", env_extra={"APPDIR": str(appdir)})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(str(appdir), done.stdout)

    def test_a_launcher_with_no_package_says_so(self):
        orphan = self.root / "bin" / "nekodrop"
        orphan.parent.mkdir(parents=True)
        shutil.copy2(LAUNCHER, orphan)
        done = run_launcher(orphan, "version")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("nekodrop", done.stderr)


class BeaconLauncherTest(unittest.TestCase):
    def test_the_beacon_launcher_explains_itself_without_touching_bluetooth(self):
        done = run_launcher(ROOT / "bin" / "nekodrop-beacon", "--help")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Bluetooth", done.stdout)


if __name__ == "__main__":
    unittest.main()

# SPDX-License-Identifier: GPL-2.0-only
"""The commands a user or a package manager actually runs."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nekodrop import cli, config, paths


class CliTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.environment = mock.patch.dict(os.environ, {
            "NEKODROP_HOME": str(self.root),
            "XDG_CONFIG_HOME": str(self.root / "config"),
            "XDG_STATE_HOME": str(self.root / "state"),
            "XDG_CACHE_HOME": str(self.root / "cache"),
            "XDG_RUNTIME_DIR": str(self.root / "run"),
            "XDG_DOWNLOAD_DIR": str(self.root / "dl"),
            "HOME": str(self.root),
        }, clear=False)
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def run_cli(self, *arguments: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            code = cli.main(list(arguments))
        return code, out.getvalue(), err.getvalue()

    def test_version(self):
        code, out, _ = self.run_cli("version")
        self.assertEqual(code, 0)
        self.assertIn("nekodrop", out)

    def test_paths_prints_every_directory(self):
        code, out, _ = self.run_cli("paths")
        self.assertEqual(code, 0)
        for key in ("kind", "root", "config", "state", "engine"):
            self.assertIn(key, out)

    def test_settings_set_and_show(self):
        code, out, _ = self.run_cli("settings", "--set", "device_name=Test Box")
        self.assertEqual(code, 0)
        saved = json.loads((self.root / "config" / "nekodrop" / "settings.json").read_text())
        self.assertEqual(saved["device_name"], "Test Box")
        code, out, _ = self.run_cli("settings", "--json")
        self.assertIn("Test Box", out)

    def test_settings_reject_an_unknown_key(self):
        code, _, err = self.run_cli("settings", "--set", "no_such_key=1")
        self.assertEqual(code, 2)
        self.assertIn("unknown setting", err)

    def test_settings_parse_booleans_and_numbers(self):
        self.run_cli("settings", "--set", "ask=false", "--set", "device_name=X")
        saved = json.loads((self.root / "config" / "nekodrop" / "settings.json").read_text())
        self.assertIs(saved["ask"], False)

    def test_doctor_explains_a_missing_engine_instead_of_crashing(self):
        code, out, _ = self.run_cli("doctor")
        self.assertIn("AirDrop engine", out)
        # No engine is staged in this temporary NEKODROP_HOME.
        self.assertEqual(code, 1)
        self.assertIn("FAIL", out)
        self.assertIn("engine.py", out)

    def test_doctor_json_is_machine_readable(self):
        code, out, _ = self.run_cli("doctor", "--json")
        payload = json.loads(out)
        self.assertIn("layout", payload)
        self.assertIn("engine", payload)
        self.assertEqual(payload["layout"]["kind"], "portable")


class SendArgumentsTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def test_a_missing_file_is_refused_before_anything_starts(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch("sys.stderr", err), \
             mock.patch.dict(os.environ, {"NEKODROP_HOME": str(self.root)}):
            code = cli.main(["send", str(self.root / "nope.txt")])
        self.assertEqual(code, 2)
        self.assertIn("not a file", err.getvalue())

    def test_the_parser_accepts_the_documented_flags(self):
        parser = cli.build_parser()
        args = parser.parse_args(["send", "a", "b", "--to", "Phone", "--search", "5",
                                  "--wait", "60", "--interface", "wlan0"])
        self.assertEqual(args.files, ["a", "b"])
        self.assertEqual(args.to, "Phone")
        self.assertEqual(args.search, 5)
        self.assertEqual(args.wait, 60)


if __name__ == "__main__":
    unittest.main()

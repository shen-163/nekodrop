# SPDX-License-Identifier: GPL-2.0-only
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock


def settings_module():
    from nekodrop import config
    return config


class SettingsTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "settings.json"
        self.config = settings_module()

    def test_defaults_have_a_name_and_a_folder(self):
        settings = self.config.Settings()
        self.assertTrue(settings.name)
        self.assertEqual(settings.ask, True)
        self.assertEqual(settings.media_format, "compatible")

    def test_save_and_load_round_trip(self):
        settings = self.config.Settings(device_name="Desk", ask=False,
                                        media_format="original", preserve_timestamps=True)
        settings.save(self.path)
        loaded = self.config.Settings.load(self.path)
        self.assertEqual(loaded.device_name, "Desk")
        self.assertFalse(loaded.ask)
        self.assertEqual(loaded.media_format, "original")
        self.assertTrue(loaded.preserve_timestamps)

    def test_file_is_private_and_written_atomically(self):
        self.config.Settings().save(self.path)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        leftovers = list(self.path.parent.glob("*.tmp"))
        self.assertEqual(leftovers, [])

    def test_unknown_keys_survive_an_older_version(self):
        self.path.write_text(json.dumps({"device_name": "A", "future_option": 7}))
        settings = self.config.Settings.load(self.path)
        self.assertEqual(settings.extra, {"future_option": 7})
        settings.save(self.path)
        raw = json.loads(self.path.read_text())
        self.assertEqual(raw["future_option"], 7)
        self.assertEqual(raw["device_name"], "A")

    def test_a_broken_file_does_not_stop_startup(self):
        self.path.write_text("{ this is not json")
        settings = self.config.Settings.load(self.path)
        self.assertTrue(settings.ask)
        self.assertTrue(self.path.with_suffix(".json.broken").exists())

    def test_directory_setting_expands_the_home_folder(self):
        settings = self.config.Settings(save_folder="~/somewhere")
        self.assertEqual(settings.folder, Path(os.path.expanduser("~/somewhere")))

    def test_engine_arguments_are_the_shared_contract(self):
        settings = self.config.Settings(device_name="Box", save_folder="/tmp/out", ask=False)
        arguments = settings.engine_arguments()
        self.assertIn("--name", arguments)
        self.assertEqual(arguments[arguments.index("--name") + 1], "Box")
        self.assertIn("--take-all", arguments)

    def test_environment_matches_the_windows_client(self):
        settings = self.config.Settings(media_format="original", preserve_timestamps=True,
                                        service_id="aabbccddeeff")
        environment = settings.engine_environment()
        self.assertEqual(environment["NEKODROP_MEDIA_MODE"], "original")
        self.assertEqual(environment["NEKODROP_PRESERVE_TIMESTAMPS"], "1")
        self.assertEqual(environment["NEKODROP_SERVICE_ID"], "aabbccddeeff")

    def test_json_view_is_json(self):
        # The command prints asdict(settings); it must not contain a Path.
        from dataclasses import asdict

        json.dumps(asdict(self.config.Settings()))


if __name__ == "__main__":
    unittest.main()

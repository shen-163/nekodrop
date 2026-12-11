# SPDX-License-Identifier: GPL-2.0-only
"""The advertisement bytes and the BlueZ conversation, without a controller."""

from __future__ import annotations

import os
import unittest
from unittest import mock

from nekodrop import beacon


class PayloadTest(unittest.TestCase):
    def test_payload_is_the_apple_airdrop_advertisement(self):
        # Type and length, then the 18 bytes they describe.
        data = beacon.payload()
        self.assertEqual(len(data), 20)
        self.assertEqual(data[1], 0x12)
        self.assertEqual(data[:2], bytes([0x05, 0x12]))
        self.assertEqual(data[2:10], bytes(8))
        self.assertEqual(data[10], 0x01)
        self.assertEqual(data[-1], 0x00)

    def test_random_hash_bytes_are_random(self):
        self.assertNotEqual(beacon.payload(), beacon.payload())

    def test_known_hashes_from_the_environment(self):
        with mock.patch.dict(os.environ, {"NEKODROP_BLE_HASHES": "0011223344556677"}):
            data = beacon.payload()
        self.assertEqual(data[11:19], bytes.fromhex("0011223344556677"))

    def test_bad_hashes_fall_back_to_random(self):
        with mock.patch.dict(os.environ, {"NEKODROP_BLE_HASHES": "not hex"}):
            data = beacon.payload()
        self.assertEqual(len(data), 20)

    def test_manufacturer_command_is_what_bluetoothctl_takes(self):
        data = bytes(range(20))
        line = beacon.manufacturer_command(data)
        self.assertTrue(line.startswith("manufacturer 0x004C "))
        self.assertEqual(len(line.split()) - 2, 20)
        self.assertIn("00 01 02", line)

    def test_trim_said_keeps_one_line(self):
        self.assertEqual(beacon.trim_said("a\n b\tc"), "a b c")
        self.assertLessEqual(len(beacon.trim_said("x" * 500)), 200)


class FakeBeacon(beacon.Beacon):
    """A beacon fed scripted bluetoothctl output instead of a real process."""

    def __init__(self, lines, **kwargs):
        super().__init__(**kwargs)
        self.lines = list(lines)
        self.commands: list[str] = []

    def _spawn(self):
        return object()  # only its identity matters to the fake

    def _send(self, *lines):
        self.commands.extend(lines)

    def _readline(self, wait):
        return self.lines.pop(0) if self.lines else None


class BeaconConversationTest(unittest.TestCase):
    def test_start_sends_the_configuration_then_advertises(self):
        fake = FakeBeacon(["bluetoothctl 5.70", "[bluetoothctl]> ",
                           "Advertising object registered"])
        with mock.patch("shutil.which", return_value="/usr/bin/bluetoothctl"), \
             mock.patch("time.sleep"):
            fake._start()
        self.assertTrue(fake.on)
        joined = "\n".join(fake.commands)
        self.assertIn("menu advertise", joined)
        self.assertIn("manufacturer 0x004C", joined)
        self.assertIn("advertise on", joined)

    def test_a_silent_bluez_gives_a_reason_not_an_exception(self):
        fake = FakeBeacon(["bluetoothctl 5.70", "[bluetoothctl]> "])
        with mock.patch("shutil.which", return_value="/usr/bin/bluetoothctl"), \
             mock.patch("time.sleep"):
            fake._start()
        self.assertFalse(fake.on)
        self.assertTrue(fake.said)

    def test_a_missing_program_gives_a_reason(self):
        fake = FakeBeacon([])
        with mock.patch("shutil.which", return_value=None):
            fake._start()
        self.assertFalse(fake.on)
        self.assertIn("not installed", fake.said)

    def test_hold_needs_a_live_advertisement(self):
        fake = FakeBeacon([])
        self.assertFalse(fake.hold(True))

    def test_repulse_needs_a_live_advertisement(self):
        fake = FakeBeacon([])
        self.assertFalse(fake.repulse())


if __name__ == "__main__":
    unittest.main()

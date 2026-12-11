# SPDX-License-Identifier: GPL-2.0-only
"""OWL supervision: channel fallback, deadlock freedom, and giving the card back.

The daemon itself needs a card, so these tests drive the state machine with a
fake process and a fake privilege answer. The deadlock test is a regression
test: `start()` must not hold the lock while a channel is being tried, because
a failed channel calls `stop()`, which needs the same lock.
"""

from __future__ import annotations

import threading
import time
import unittest
from unittest import mock

from nekodrop import awdl, host, privileges


class FakeProcess:
    def __init__(self, pid=4242):
        self.pid = pid
        self._returncode = None
        self.terminated = False

    def poll(self):
        return self._returncode

    def wait(self, timeout=None):
        self._returncode = 0
        return 0

    def terminate(self):
        self.terminated = True
        self._returncode = -15

    def kill(self):
        self.terminated = True
        self._returncode = -9


class AwdlStateMachineTest(unittest.TestCase):
    def make(self, **kwargs):
        daemon = awdl.Awdl(command="/bin/true", interface="lo", **kwargs)
        daemon.channels = (6, 44)
        return daemon

    def run_with_timeout(self, function, seconds=10):
        result = {}

        def target():
            result["value"] = function()

        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        thread.join(seconds)
        self.assertFalse(thread.is_alive(), "the call deadlocked")
        return result["value"]

    def test_a_refused_channel_is_tried_on_the_next_one(self):
        daemon = self.make()
        seen = []

        def start_one(channel):
            seen.append(channel)
            if channel == 44:
                daemon.process = FakeProcess()
                return awdl.AwdlState(True, 44, "lo", "up", 4242, "direct")
            return awdl.AwdlState(False, channel, "lo", "channel refused")

        with mock.patch.object(privileges, "acquire",
                               lambda: privileges.CardAccess("direct", "test")), \
             mock.patch.object(daemon, "_start_one", start_one):
            state = self.run_with_timeout(daemon.start)
        self.assertTrue(state.running)
        self.assertEqual(state.channel, 44)
        self.assertEqual(seen, [6, 44])

    def test_every_channel_failing_does_not_deadlock(self):
        daemon = self.make()

        def start_one(channel):
            return awdl.AwdlState(False, channel, "lo", f"channel {channel} refused")

        with mock.patch.object(privileges, "acquire",
                               lambda: privileges.CardAccess("direct", "test")), \
             mock.patch.object(daemon, "_start_one", start_one), \
             mock.patch.object(daemon, "_release_access") as released:
            state = self.run_with_timeout(daemon.start)
        self.assertFalse(state.running)
        self.assertIn("44", state.detail)
        # The card must be given back once no channel worked.
        released.assert_called_once()

    def test_stop_does_not_hold_the_lock_while_waiting(self):
        daemon = self.make()
        process = FakeProcess()
        daemon.process = process
        daemon.owner = "direct"
        other = {}

        def observe():
            # A state query during the stop wait must not block.
            start = time.monotonic()
            daemon.status()
            other["waited"] = time.monotonic() - start

        with mock.patch.object(daemon, "_release_access"):
            watcher = threading.Thread(target=observe)
            watcher.start()
            watcher.join(5)
            daemon.stop()
        self.assertFalse(watcher.is_alive())
        self.assertLess(other["waited"], 1.0)
        self.assertTrue(process.terminated)

    def test_a_service_owned_link_reports_running_from_systemd(self):
        daemon = self.make()
        with mock.patch.object(privileges, "acquire",
                               lambda: privileges.CardAccess("service", "unit")), \
             mock.patch.object(privileges, "service_active", return_value=True):
            state = daemon.start()
        self.assertTrue(state.running)
        self.assertEqual(state.owner, "service")
        with mock.patch.object(privileges, "service_active", return_value=True):
            self.assertTrue(daemon.alive())
        with mock.patch.object(privileges, "service_active", return_value=False):
            self.assertFalse(daemon.alive())

    def test_no_permission_and_no_service_explains_both_routes(self):
        daemon = self.make()
        with mock.patch.object(privileges, "acquire",
                               lambda: privileges.CardAccess("none", "no CAP_NET_ADMIN")), \
             mock.patch.object(daemon, "_start_one") as never:
            state = daemon.start()
        self.assertFalse(state.running)
        self.assertIn("CAP_NET_ADMIN", state.detail)
        never.assert_not_called()

    def test_preflight_lists_the_first_missing_requirement(self):
        daemon = self.make()
        with mock.patch.object(daemon, "resolve", return_value=None):
            state = daemon.preflight()
        self.assertIn("owl not found", state.detail)

        with mock.patch.object(daemon, "resolve", return_value="/usr/bin/owl"), \
             mock.patch.object(host, "wifi_interfaces", return_value=[]):
            state = daemon.preflight()
        self.assertIn("no wireless interface", state.detail)

        fake_wifi = [host.Interface(name="wlan0", index=3, kind="wifi", wireless=True)]
        with mock.patch.object(daemon, "resolve", return_value="/usr/bin/owl"), \
             mock.patch.object(host, "wifi_interfaces", return_value=fake_wifi), \
             mock.patch.object(host, "monitor_capable", return_value=(False, "no monitor mode")):
            state = daemon.preflight()
        self.assertIn("no monitor mode", state.detail)


class WatchdogTest(unittest.TestCase):
    def test_the_watchdog_restarts_a_dead_daemon(self):
        daemon = mock.MagicMock()
        daemon.alive.return_value = False
        daemon.start.return_value = awdl.AwdlState(True, 6, "lo", "up", 1, "direct")
        watchdog = awdl.AwdlSupervisor(daemon, interval=0.05)
        watchdog.start()
        time.sleep(0.4)
        watchdog.stop()
        self.assertGreaterEqual(daemon.start.call_count, 1)
        daemon.stop.assert_called()


if __name__ == "__main__":
    unittest.main()

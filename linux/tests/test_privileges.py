# SPDX-License-Identifier: GPL-2.0-only
"""Choosing how to take the card, and always giving it back on failure."""

from __future__ import annotations

import unittest
from unittest import mock

from nekodrop import privileges


class AcquireTest(unittest.TestCase):
    def test_capabilities_win_and_nothing_is_started(self):
        with mock.patch.object(privileges, "can_take_card", return_value=(True, "CAP_NET_ADMIN")), \
             mock.patch.object(privileges, "start_service") as started:
            access = privileges.acquire()
        self.assertEqual(access.kind, "direct")
        started.assert_not_called()

    def test_the_service_is_used_when_the_process_has_no_capabilities(self):
        with mock.patch.object(privileges, "can_take_card", return_value=(False, "no caps")), \
             mock.patch.object(privileges, "service_available", return_value=True), \
             mock.patch.object(privileges, "service_active", return_value=False), \
             mock.patch.object(privileges, "start_service", return_value=(True, "")), \
             mock.patch.object(privileges, "wait_for_awdl", return_value=True):
            access = privileges.acquire()
        self.assertEqual(access.kind, "service")
        self.assertTrue(access.started_here)

    def test_a_service_that_creates_no_interface_is_stopped_again(self):
        with mock.patch.object(privileges, "can_take_card", return_value=(False, "no caps")), \
             mock.patch.object(privileges, "service_available", return_value=True), \
             mock.patch.object(privileges, "service_active", return_value=False), \
             mock.patch.object(privileges, "start_service", return_value=(True, "")), \
             mock.patch.object(privileges, "wait_for_awdl", return_value=False), \
             mock.patch.object(privileges, "stop_service") as stopped:
            access = privileges.acquire()
        self.assertEqual(access.kind, "none")
        self.assertIn("no awdl0", access.detail)
        stopped.assert_called_once()

    def test_an_already_running_service_is_not_stopped_on_a_later_failure(self):
        with mock.patch.object(privileges, "can_take_card", return_value=(False, "no caps")), \
             mock.patch.object(privileges, "service_available", return_value=True), \
             mock.patch.object(privileges, "service_active", return_value=True), \
             mock.patch.object(privileges, "start_service", return_value=(True, "")), \
             mock.patch.object(privileges, "wait_for_awdl", return_value=False), \
             mock.patch.object(privileges, "stop_service") as stopped:
            access = privileges.acquire()
        self.assertEqual(access.kind, "none")
        stopped.assert_not_called()

    def test_no_capabilities_and_no_package_names_both_ways_out(self):
        with mock.patch.object(privileges, "can_take_card", return_value=(False, "no CAP_NET_ADMIN")), \
             mock.patch.object(privileges, "service_available", return_value=False):
            access = privileges.acquire()
        self.assertEqual(access.kind, "none")
        self.assertIn("sudo", access.detail)
        self.assertIn(privileges.SERVICE, access.detail)

    def test_release_only_stops_what_this_session_started(self):
        mine = privileges.CardAccess("service", "unit", started_here=True)
        theirs = privileges.CardAccess("service", "unit", started_here=False)
        with mock.patch.object(privileges, "stop_service") as stopped:
            mine.release()
            theirs.release()
        stopped.assert_called_once()

    def test_release_does_nothing_for_a_direct_take(self):
        with mock.patch.object(privileges, "stop_service") as stopped:
            privileges.CardAccess("direct", "caps").release()
        stopped.assert_not_called()


if __name__ == "__main__":
    unittest.main()

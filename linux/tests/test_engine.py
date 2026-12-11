# SPDX-License-Identifier: GPL-2.0-only
"""Drive the staged engine through the same JSON contract the UI uses.

This is the integration test that matters for the port: if it passes, the
Linux client can start the patched shared engine, receive its events, send a
file to another instance of itself, and stop it cleanly. No Wi-Fi card, no
root and no Bluetooth are involved -- the engine runs in its ``--loopback``
mode, which is exactly what the Windows CI uses for the same reason.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from nekodrop import config, engine, paths


def staged_engine() -> Path | None:
    layout = paths.resolve()
    return layout.engine()


@unittest.skipIf(staged_engine() is None,
                 "the patched engine is not staged (run linux/scripts/stage-engine.sh)")
class EngineTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.received = self.root / "received"
        self.received.mkdir()

    def settings(self, **values) -> config.Settings:
        values.setdefault("device_name", "Linux Receiver")
        values.setdefault("save_folder", str(self.received))
        values.setdefault("ask", False)
        values.setdefault("beacon", "off")
        return config.Settings(**values)

    def wait_for(self, events: list[dict], name: str, timeout: float = 15.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for event in events:
                if event.get("event") == name:
                    return event
            time.sleep(0.05)
        self.fail(f"no {name!r} event; got {[e.get('event') for e in events]}")

    def test_engine_starts_and_speaks_its_protocol(self):
        events: list[dict] = []
        runner = engine.Engine(extra_arguments=["--loopback", "--port", "0"],
                               on_event=events.append)
        try:
            runner.start(self.settings())
            ready = self.wait_for(events, "ready")
            self.assertEqual(ready["protocol"], engine.ENGINE_PROTOCOL)
            self.assertEqual(ready["name"], "Linux Receiver")
        finally:
            runner.stop()

    def test_one_engine_sends_a_file_to_another(self):
        receiver_events: list[dict] = []
        receiver = engine.Engine(extra_arguments=["--loopback", "--peer", "[::1]:0"],
                                 on_event=receiver_events.append)
        receiver.start(self.settings(device_name="Receiver"))
        try:
            receiving = self.wait_for(receiver_events, "receiving")
            self.assertTrue(receiving["on"])
            port = receiving["port"]

            sent_file = self.root / "hello.txt"
            sent_file.write_text("hello from linux\n" * 100)

            sender_events: list[dict] = []
            sender = engine.Engine(
                extra_arguments=["--loopback", "--peer", f"[::1]:{port}"],
                on_event=sender_events.append)
            sender.start(self.settings(device_name="Sender"))
            try:
                sender.look(True)
                peer = self.wait_for(sender_events, "peer")
                sender.transfer("t1", peer["id"], [str(sent_file)])
                done = self.wait_for(sender_events, "send", timeout=30)
                # progress events carry other states first; find the terminal one
                deadline = time.monotonic() + 30
                while done.get("state") != "sent" and time.monotonic() < deadline:
                    time.sleep(0.05)
                    done = next((e for e in sender_events
                                 if e.get("event") == "send" and e.get("state") == "sent"), done)
                self.assertEqual(done["state"], "sent")
                self.wait_for(receiver_events, "stored", timeout=15)
            finally:
                sender.stop()
        finally:
            receiver.stop()
        self.assertTrue((self.received / "hello.txt").is_file())
        self.assertIn("hello from linux", (self.received / "hello.txt").read_text())

    def test_stop_ends_the_whole_process_group(self):
        events: list[dict] = []
        runner = engine.Engine(extra_arguments=["--loopback", "--port", "0"],
                               on_event=events.append)
        runner.start(self.settings())
        self.wait_for(events, "ready")
        process = runner.process
        self.assertIsNotNone(process)
        runner.stop()
        self.assertIsNotNone(process.poll())
        self.wait_for(events, "engine-exited")

    def test_apply_updates_name_and_folder(self):
        events: list[dict] = []
        runner = engine.Engine(extra_arguments=["--loopback", "--port", "0"],
                               on_event=events.append)
        runner.start(self.settings())
        try:
            self.wait_for(events, "ready")
            new_folder = self.root / "elsewhere"
            new_folder.mkdir()
            changed = self.settings(device_name="Renamed", save_folder=str(new_folder))
            self.assertTrue(runner.apply(changed))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                settings_event = next((e for e in events if e.get("event") == "settings"),
                                      None)
                if settings_event and settings_event.get("name") == "Renamed":
                    break
                time.sleep(0.05)
            else:
                self.fail("the engine did not report the new settings")
            self.assertEqual(settings_event["folder"], str(new_folder))
        finally:
            runner.stop()

    def test_commands_fail_when_the_engine_is_not_running(self):
        runner = engine.Engine()
        self.assertFalse(runner.look(True))
        self.assertFalse(runner.answer("r1", True))
        self.assertFalse(runner.transfer("t1", "peer", ["x"]))
        self.assertFalse(runner.stop())


class LookupTest(unittest.TestCase):
    def test_a_missing_engine_explains_where_it_looked(self):
        with tempfile.TemporaryDirectory() as work:
            from dataclasses import replace

            nowhere = Path(work)
            layout = paths.Layout(
                kind="test", root=nowhere, engine_dir=nowhere / "nowhere",
                libexec=nowhere / "libexec", share=nowhere / "share",
                bin=nowhere / "bin", config=nowhere / "config",
                state=nowhere / "state", cache=nowhere / "cache",
                runtime=nowhere / "run", downloads=nowhere / "dl",
            )
            runner = engine.Engine(layout)
            with self.assertRaises(engine.EngineError) as caught:
                runner.entry()
            self.assertIn("airdrop/engine.py", str(caught.exception))
            self.assertIn("nowhere", str(caught.exception))


if __name__ == "__main__":
    unittest.main()

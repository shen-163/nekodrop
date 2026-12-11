# SPDX-License-Identifier: GPL-2.0-only
"""The packaging files must agree with the code that uses them.

A unit file that names a script the .deb does not install, or a config key
that the wrapper does not read, fails only on a user's machine. These tests
check the pieces against each other, and run the wrappers for real against a
fake OWL.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGING = ROOT / "linux" / "packaging"


class SystemdUnitTest(unittest.TestCase):
    def setUp(self):
        self.unit = (PACKAGING / "systemd" / "nekodrop-owl.service").read_text()
        self.wrapper = PACKAGING / "libexec" / "owl.sh"
        self.restore = PACKAGING / "libexec" / "owl-restore.sh"

    def test_every_script_the_unit_runs_is_installed(self):
        for key in ("ExecStart", "ExecStopPost"):
            match = re.search(rf"^{key}=(\S+)$", self.unit, re.MULTILINE)
            self.assertIsNotNone(match, f"{key} missing")
            script = Path(match.group(1))
            self.assertEqual(script.parent, Path("/usr/libexec/nekodrop"))
            self.assertTrue((PACKAGING / "libexec" / script.name).is_file(),
                            f"{script.name} is not in packaging/libexec")

    def test_capabilities_are_exactly_what_owl_needs(self):
        self.assertIn("AmbientCapabilities=CAP_NET_ADMIN CAP_NET_RAW", self.unit)
        self.assertIn("CapabilityBoundingSet=CAP_NET_ADMIN CAP_NET_RAW", self.unit)
        # A card takeover does not need to load modules or mount anything.
        # Only the directives matter: the comments deliberately mention what
        # is *not* granted.
        directives = "\n".join(line for line in self.unit.splitlines()
                               if line and not line.lstrip().startswith("#"))
        for forbidden in ("CAP_SYS_ADMIN", "CAP_SYS_MODULE", "CAP_DAC_OVERRIDE"):
            self.assertNotIn(forbidden, directives)

    def test_the_unit_does_not_restart_forever(self):
        self.assertIn("Restart=no", self.unit)
        self.assertIn("StartLimitBurst=", self.unit)

    def test_it_is_not_started_at_boot(self):
        # WantedBy=multi-user.target enables the unit but nothing starts it
        # until the client asks: a machine that never uses AirDrop must keep
        # its Wi-Fi.
        self.assertIn("WantedBy=multi-user.target", self.unit)
        self.assertNotIn("WantedBy=multi-user.target\n\n[Service]\nExecStart", self.unit)

    def test_the_wrapper_reads_the_keys_the_client_writes(self):
        from nekodrop import config

        keys = set(re.findall(r"^\s*(\w+)\)\s*\w+=\$value", self.wrapper.read_text(),
                              re.MULTILINE))
        self.assertTrue({"interface", "channel", "awdl_interface"} <= keys)
        # The client's settings call the interface `interface`; if that name
        # ever changes, the unit would silently auto-detect instead.
        self.assertIn("interface", {f.name for f in __import__("dataclasses").fields(config.Settings)})


class WrapperTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.work = Path(self.temporary.name)
        (self.work / "bin").mkdir()
        fake = self.work / "bin" / "owl"
        fake.write_text("#!/bin/sh\necho \"ARGV: $*\"\n")
        fake.chmod(0o755)
        self.config = self.work / "owl.conf"
        self.config.write_text("interface=wlan9\nchannel=44\nawdl_interface=awdl9\n")

    def run_script(self, name: str) -> str:
        environment = dict(os.environ)
        environment.update({
            "NEKODROP_OWL_CONF": str(self.config),
            "NEKODROP_OWL": str(self.work / "bin" / "owl"),
        })
        done = subprocess.run(["sh", str(PACKAGING / "libexec" / name)],
                              capture_output=True, text=True, env=environment, timeout=20)
        return (done.stdout or "") + (done.stderr or "")

    def test_the_wrapper_passes_the_configured_card_and_channel(self):
        output = self.run_script("owl.sh")
        self.assertIn("ARGV: -i wlan9 -c 44 -h awdl9", output)

    def test_the_restore_script_succeeds_without_the_card(self):
        # It must never fail the unit's cleanup, even on a machine whose
        # interface disappeared while OWL had it.
        self.config.write_text("interface=definitely-not-a-nic\n")
        output = self.run_script("owl-restore.sh")
        self.assertNotIn("Traceback", output)


class DebianControlTest(unittest.TestCase):
    def test_the_build_script_stages_what_the_unit_and_desktop_files_name(self):
        script = (PACKAGING / "build-deb.sh").read_text()
        for needed in ("usr/libexec/nekodrop/owl.sh",
                       "usr/libexec/nekodrop/owl-restore.sh",
                       "usr/libexec/nekodrop/owl",
                       "usr/lib/systemd/system/nekodrop-owl.service",
                       "usr/share/polkit-1/rules.d/50-nekodrop-owl.rules",
                       "usr/share/nekodrop/airdrop",
                       "usr/share/applications/nekodrop.desktop"):
            self.assertIn(needed, script, f"{needed} is never installed")

    def test_only_what_airdrop_cannot_work_without_is_a_hard_dependency(self):
        import re
        control = (PACKAGING / "build-deb.sh").read_text()
        depends = re.search(r"^Depends: (.+)$", control, re.MULTILINE).group(1)
        # Bluetooth, notifications and the tray all degrade to a warning
        # (`nekodrop doctor` names them), so they must not stop an install on
        # a headless or Bluetooth-less machine.
        for soft in ("bluez", "libnotify", "python3-gi", "gir1.2"):
            self.assertNotIn(soft, depends)
        for hard in ("python3", "iw", "iproute2"):
            self.assertIn(hard, depends)

    def test_the_control_template_cannot_run_commands(self):
        # build-deb.sh writes DEBIAN/control from an unquoted heredoc, so a
        # backtick or $( ) in its text is executed while building (this
        # happened once: the description named `nekodrop doctor`).
        script = (PACKAGING / "build-deb.sh").read_text()
        start = script.index("<<CONTROL")
        body = script[start:script.index("\nCONTROL", start)]
        self.assertNotIn("`", body)
        self.assertNotIn("$(", body)

    def test_the_polkit_rule_grants_only_this_unit(self):
        rule = (PACKAGING / "polkit" / "50-nekodrop-owl.rules").read_text()
        self.assertIn("org.freedesktop.systemd1.manage-units", rule)
        self.assertIn('action.lookup("unit") == "nekodrop-owl.service"', rule)
        self.assertIn("subject.local && subject.active", rule)

    def test_desktop_entries_point_at_real_commands(self):
        for name in ("nekodrop.desktop", "nekodrop-send.desktop"):
            text = (PACKAGING / "desktop" / name).read_text()
            executable = re.search(r"^Exec=(\S+)", text, re.MULTILINE).group(1)
            self.assertIn(executable, ("nekodrop",))
            self.assertIn(f"TryExec={executable}", text)


if __name__ == "__main__":
    unittest.main()

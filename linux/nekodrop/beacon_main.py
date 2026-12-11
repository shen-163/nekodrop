# SPDX-License-Identifier: GPL-2.0-only
"""``nekodrop-beacon``: the Bluetooth advertisement as its own process.

winawdl's engine starts a program that prints ``advertising`` and then stays
alive; on Windows that is ``airdrop-beacon.ps1``, here it is this entry point.
Keeping it a separate process is what the engine expects (it kills the process
to stop advertising), and it also keeps the BlueZ session out of the engine's
own signal handling.

The environment contract is the PowerShell script's, byte for byte:

``NEKODROP_BEACON_PULSE``      file whose mtime is a re-pulse request
``NEKODROP_BEACON_PULSE.hold`` file whose existence pauses advertising
``NEKODROP_BEACON_MODE``       "looking" or "standby" (standby re-pulses)
``NEKODROP_BEACON_STANDBY_S``  seconds between standby re-pulses
``NEKODROP_BEACON_PARENT_PID`` exit when that process is gone

This makes the engine's existing Beacon class work unchanged, including its
``repulse()`` and ``hold()`` methods, which only touch those files.
"""

from __future__ import annotations

import logging
import os
import sys
import time
from pathlib import Path

from . import beacon as beacon_module


def parent_alive(pid: int) -> bool:
    if pid <= 0:
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "-h" in argv or "--help" in argv:
        # The engine starts this with no arguments; --help exists so a person
        # (and `nekodrop doctor`) can ask what it does without touching BlueZ.
        print(__doc__.strip())
        return 0
    logging.basicConfig(level=logging.DEBUG if "-v" in argv or "--verbose" in argv
                        else logging.WARNING,
                        stream=sys.stderr, format="%(levelname)s %(message)s")
    parent = int(os.environ.get("NEKODROP_BEACON_PARENT_PID") or 0)
    pulse_file = os.environ.get("NEKODROP_BEACON_PULSE") or ""
    mode_file = os.environ.get("NEKODROP_BEACON_MODE") or ""
    hold_file = pulse_file + ".hold" if pulse_file else ""
    standby = float(os.environ.get("NEKODROP_BEACON_STANDBY_S") or 0)

    adapter = os.environ.get("NEKODROP_BEACON_ADAPTER") or None
    command = os.environ.get("NEKODROP_BEACON_BLUEZ") or "bluetoothctl"
    state = beacon_module.Beacon(adapter=adapter, command=command, standby_pulse=0)
    with state:
        if not state.on:
            # The engine reads this line; its Beacon turns an empty answer into
            # "no answer" and warns. Say why instead.
            print(beacon_module.trim_said(state.said or "Bluetooth advertising failed"),
                  flush=True)
            return 1
        print(beacon_module.BEACON_READY, flush=True)
        last_pulse = _mtime(pulse_file)
        next_standby = time.monotonic() + standby if standby > 0 else None
        while True:
            time.sleep(0.5)
            if not parent_alive(parent):
                break
            if not state.process or state.process.poll() is not None:
                break
            held = bool(hold_file) and os.path.exists(hold_file)
            if held != state._held:
                state.hold(held)
            if held:
                continue
            stamp = _mtime(pulse_file)
            pulse = stamp is not None and (last_pulse is None or stamp > last_pulse)
            if pulse:
                last_pulse = stamp
            looking = _mode(mode_file) == "looking"
            if not pulse and not looking and next_standby is not None \
                    and time.monotonic() >= next_standby:
                pulse = True
            if pulse:
                state.repulse()
                if next_standby is not None:
                    next_standby = time.monotonic() + standby
    return 0


def _mtime(path: str) -> float | None:
    if not path:
        return None
    try:
        return Path(path).stat().st_mtime
    except OSError:
        return None


def _mode(path: str) -> str:
    if not path:
        return "looking"
    try:
        return Path(path).read_text(encoding="ascii", errors="replace").strip()
    except OSError:
        return "looking"


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

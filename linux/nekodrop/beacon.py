# SPDX-License-Identifier: GPL-2.0-only
"""The Bluetooth advertisement that wakes nearby Apple devices up for AirDrop.

Windows does this through WinRT (``installer/airdrop-beacon.ps1``). On Linux the
same bytes go out through BlueZ: an LE advertisement with Apple's company id
(``0x004C``) and the 18-byte AirDrop payload, which is what a MacBook sends when
its share sheet opens. iOS then turns AWDL on and announces itself, so the
computer can find it without the user touching the phone.

The payload (the same one the PowerShell script builds)::

    05 12  <8 zero bytes>  01  <8 bytes of hashes>  00

``05`` is the AirDrop type, ``12`` its length, ``01`` the protocol version.
The hashes stand for the sender's contact details; they are random unless
``NEKODROP_BLE_HASHES`` carries the owner's prefixes (Contacts Only), exactly
like on Windows.

Why a separate process: ``bluetoothctl`` is the one BlueZ client present on
every distribution without an extra D-Bus library, and its ``advertise``
submenu can set manufacturer data by hand. It is driven line by line, and
"Advertising object registered" is its confirmation that the kernel took the
advertisement.

The three behaviours the PowerShell script implements are kept, because iOS
depends on them:

* **hold** — while a file is arriving the advertisement is stopped, so
  Bluetooth does not take airtime from the transfer on combo cards (#393).
* **re-pulse** — a 2.5 s off/on edge, so iOS's sharingd does not deduplicate
  the advertisement it already saw.
* **standby** — a periodic re-pulse while the receiver waits.

Everything here degrades to ``self.on == False`` with a reason: a computer
with no Bluetooth can still receive from an iPhone whose share sheet is open.
"""

from __future__ import annotations

import logging
import os
import random
import select
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass

APPLE_COMPANY_ID = 0x004C
BEACON_READY = "advertising"
# BlueZ's own words when the advertisement is live.
REGISTERED = "Advertising object registered"
# How long a repulse keeps the advertisement down: iOS ignores an advertisement
# that never disappears, so a pause is what makes it look again.
PULSE_OFF_SECONDS = 2.5
# A standby receiver re-pulses this often; empty/0 disables it.
STANDBY_PULSE_SECONDS = 30.0


def payload(hashes: bytes | None = None) -> bytes:
    """The 18 bytes of AirDrop advertisement data.

    `hashes` is the 8-byte contact prefix set the engine may pass in
    ``NEKODROP_BLE_HASHES``; otherwise fresh random bytes make the computer
    visible to everyone, like winawdl.
    """
    known = os.environ.get("NEKODROP_BLE_HASHES", "")
    if hashes is None:
        if len(known) == 16:
            try:
                hashes = bytes.fromhex(known)
            except ValueError:
                hashes = None
        if hashes is None:
            hashes = bytes(random.getrandbits(8) for _ in range(8))
    return bytes([0x05, 0x12]) + bytes(8) + bytes([0x01]) + hashes + bytes([0x00])


def manufacturer_command(data: bytes | None = None) -> str:
    data = payload() if data is None else data
    return "manufacturer 0x%04X %s" % (APPLE_COMPANY_ID, " ".join(f"{b:02X}" for b in data))


def trim_said(text: str, limit: int = 200) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


@dataclass
class BeaconState:
    on: bool
    reason: str = ""

    def __bool__(self) -> bool:
        return self.on


class Beacon:
    """One BlueZ advertisement, held open for as long as it is needed.

    ``__enter__`` starts it, ``repulse()`` does the off/on edge iOS reacts to,
    ``hold()`` pauses it for the length of a transfer, ``__exit__`` takes it
    down. Instances are reference counted per process so the receiver's
    standby advertisement and a send's wake-up call share the same kernel
    object instead of fighting over the controller.
    """

    _lock = threading.Lock()
    _owner: "Beacon | None" = None
    _refs = 0
    _looking_refs = 0

    def __init__(self, adapter: str | None = None, command: str = "bluetoothctl",
                 enabled: bool = True, pulse_off: float = PULSE_OFF_SECONDS,
                 standby_pulse: float = 0.0, role: str = "looking"):
        self.adapter = adapter
        self.command = command
        self.enabled = enabled
        self.pulse_off = pulse_off
        self.standby_pulse = standby_pulse
        self.role = role
        self.process: subprocess.Popen[str] | None = None
        self.on = False
        self.said = ""
        self._proxy = False
        self._held = False
        self._lines: list[str] = []
        self._lines_lock = threading.Lock()
        self._pump_thread: threading.Thread | None = None
        self._stop_pump = threading.Event()
        self._pump_done = threading.Event()
        self._stop_event = threading.Event()
        self._standby_thread: threading.Thread | None = None

    # -- lifecycle ---------------------------------------------------------
    def __enter__(self) -> "Beacon":
        if not self.enabled:
            self.said = "disabled"
            return self
        with Beacon._lock:
            owner = Beacon._owner
            alive = owner is not None and owner.on and owner.process is not None \
                and owner.process.poll() is None
            if alive:
                Beacon._refs += 1
                if self.role == "looking":
                    Beacon._looking_refs += 1
                self._proxy = True
                self.on = True
                self.said = owner.said
                self.process = None
                return self
            self._start()
            if self.on:
                Beacon._owner = self
                Beacon._refs = 1
                Beacon._looking_refs = 1 if self.role == "looking" else 0
        self._start_standby()
        return self

    def __exit__(self, *_exc) -> None:
        to_close: Beacon | None = None
        with Beacon._lock:
            if self._proxy:
                self._proxy = False
                if self.role == "looking" and Beacon._looking_refs > 0:
                    Beacon._looking_refs -= 1
                Beacon._refs = max(0, Beacon._refs - 1)
                owner = Beacon._owner
                if owner is not None and owner is not self and Beacon._refs and not Beacon._looking_refs:
                    owner.role = "standby"
                return
            if Beacon._owner is self:
                if self.role == "looking" and Beacon._looking_refs > 0:
                    Beacon._looking_refs -= 1
                Beacon._refs = max(0, Beacon._refs - 1)
                if Beacon._refs == 0:
                    Beacon._owner = None
                    to_close = self
                else:
                    self.role = "standby"
            else:
                to_close = self
        if to_close is not None:
            to_close._stop()
            to_close._stop_standby()

    # -- the actual listener ----------------------------------------------
    def _spawn(self) -> subprocess.Popen[str]:
        environment = dict(os.environ)
        # bluetoothctl colours and rewrites its prompt on a tty; a pipe with a
        # dumb terminal gets plain, line-buffered output.
        environment["TERM"] = "dumb"
        return subprocess.Popen(
            [self.command],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1, env=environment,
        )

    def _send(self, *lines: str) -> None:
        self._send_to(self.process, *lines)

    @staticmethod
    def _send_to(process, *lines: str) -> None:
        # The lock lives on the instance that owns the process; _send_to is a
        # static helper so _kill can still write after self.process is cleared.
        stdin = getattr(process, "stdin", None) if process is not None else None
        if stdin is None:
            return
        try:
            for line in lines:
                stdin.write(line + "\n")
            stdin.flush()
        except (BrokenPipeError, ValueError, OSError):
            pass

    def _pump(self, process=None) -> None:
        """Drain bluetoothctl's stdout into `self._lines`.

        This is not optional: bluetoothctl prints its entire command list on
        start (about 130 lines) and a second menu on `menu advertise`. If
        nobody reads, the pipe fills, bluetoothctl blocks on write, and the
        commands after it-- including `advertise off` -- are never processed.
        The symptom is leaked advertisements (BlueZ's ActiveInstances climbs)
        and a start that works only some of the time.
        """
        stream = getattr(process if process is not None else self.process, "stdout", None)
        if stream is None:
            return
        while not self._stop_pump.is_set():
            try:
                line = stream.readline()
            except (ValueError, OSError):
                break
            if not line:
                break
            with self._lines_lock:
                self._lines.append(line)
                # No consumer after start-up: keep it bounded.
                if len(self._lines) > 4096:
                    del self._lines[:2048]
        self._pump_done.set()

    def _readline(self, wait: float) -> str | None:
        """The next line, "" on timeout, or None once bluetoothctl ended."""
        deadline = time.monotonic() + max(wait, 0.0)
        while True:
            with self._lines_lock:
                if self._lines:
                    return self._lines.pop(0)
            if self._pump_done.is_set():
                return None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return ""
            time.sleep(min(0.02, remaining))

    def _wait_for(self, needle: str, seconds: float) -> bool:
        """Read bluetoothctl's output until it says `needle` or time runs out."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            line = self._readline(0.25)
            if line is None:
                return False
            if not line:
                continue
            if needle in line:
                return True
        return False

    def _await_prompt(self, seconds: float = 8.0) -> bool:
        """Wait for bluetoothctl's first prompt.

        It prints its whole command list once it has connected to bluetoothd.
        Commands written before that prompt are read before the menu system
        is ready, and `advertise on` is then silently lost.
        """
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            line = self._readline(0.25)
            if line is None:
                return False
            if not line:
                continue
            # The prompt is "[<adapter name]>", with colour escapes around it.
            if "]> " in line or line.rstrip().endswith(">"):
                return True
        return False

    def _start_pump(self) -> None:
        self._stop_pump.clear()
        self._pump_done.clear()
        with self._lines_lock:
            self._lines.clear()
        self._pump_thread = threading.Thread(target=self._pump, args=(self.process,),
                                             name="bluetoothctl-out", daemon=True)
        self._pump_thread.start()

    def _stop_pump_thread(self) -> None:
        self._stop_pump.set()
        thread, self._pump_thread = self._pump_thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.5)

    def _start(self) -> None:
        if shutil.which(self.command) is None:
            self.said = f"{self.command} not installed (bluez-utils)"
            return
        # BlueZ sometimes aborts the first publisher while the controller is
        # still settling; the PowerShell script retries three times too.
        for attempt in range(3):
            try:
                self.process = self._spawn()
                self._start_pump()
                if not self._await_prompt():
                    self.said = "bluetoothctl did not start"
                    self._kill()
                    continue
                self._send(
                    f"select {self.adapter}" if self.adapter else "list",
                    "menu advertise",
                    "clear",
                    manufacturer_command(),
                    "back",
                    "advertise on",
                )
                self.on = self._wait_for(REGISTERED, seconds=10.0)
            except OSError as error:
                self.said = str(error)
                self.on = False
            if self.on:
                break
            self.said = self.said or "BlueZ did not start advertising"
            self._kill()
            time.sleep(0.5)
        self.said = "" if self.on else (self.said or "BlueZ did not start advertising")
        if self.on:
            logging.info("Bluetooth beacon on (%s)", self.adapter or "default adapter")
        else:
            logging.warning("no Bluetooth beacon (%s): an iPhone only lists this "
                            "computer while its own share sheet is open", self.said)

    def _kill(self) -> None:
        process, self.process = self.process, None
        self._stop_pump_thread()
        self._send_to(process, "advertise off", "quit")
        if process is None:
            return
        stdin = getattr(process, "stdin", None)
        try:
            if stdin is not None:
                stdin.write("quit\n")
                stdin.flush()
        except (OSError, ValueError):
            pass
        wait = getattr(process, "wait", None)
        if wait is not None:
            try:
                wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                try:
                    wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
        self.on = False

    def _stop(self) -> None:
        self._stop_standby()
        self._send("advertise off", "quit")
        process, self.process = self.process, None
        self._stop_pump_thread()
        if process is not None and hasattr(process, "wait"):
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
        self.on = False
        self._held = False

    # -- the off/on edge ---------------------------------------------------
    def repulse(self) -> bool:
        """Stop advertising for a moment and start again.

        An iPhone that already saw this advertisement ignores it; the gap is
        what makes iOS wake its AWDL again. Returns whether the edge happened.
        """
        if self._proxy:
            with Beacon._lock:
                owner = Beacon._owner
            return owner.repulse() if owner is not None and owner is not self else False
        if not self.on or self.process is None:
            return False
        if self._held:
            return False
        self._send("advertise off")
        time.sleep(self.pulse_off)
        self._send("advertise on")
        return True

    def hold(self, on: bool) -> bool:
        """Pause (or resume) advertising; the PowerShell script's ``.hold`` file.

        Returns True when the state was carried out. A transfer holds the
        advertisement so Bluetooth does not share a combo card's airtime.
        """
        if self._proxy:
            with Beacon._lock:
                owner = Beacon._owner
            return owner.hold(on) if owner is not None and owner is not self else False
        if not self.on:
            return False
        self._held = bool(on)
        self._send("advertise off" if on else "advertise on")
        return True

    # -- standby -----------------------------------------------------------
    def _start_standby(self) -> None:
        if self.standby_pulse <= 0 or self._standby_thread is not None:
            return
        self._stop_event.clear()
        self._standby_thread = threading.Thread(target=self._standby_loop,
                                                name="beacon-standby", daemon=True)
        self._standby_thread.start()

    def _stop_standby(self) -> None:
        self._stop_event.set()
        thread, self._standby_thread = self._standby_thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)

    def _standby_loop(self) -> None:
        while not self._stop_event.wait(self.standby_pulse):
            if self.role != "standby" or self._held:
                continue
            self.repulse()


class StandbyBeacon(Beacon):
    """A beacon whose only job is to keep the computer visible to iPhones.

    The tray app calls ``start()``/``stop()``; it is otherwise the same
    reference-counted object, so a send can join it.
    """

    def __init__(self, *args, standby_pulse: float = STANDBY_PULSE_SECONDS, **kwargs):
        kwargs.setdefault("role", "standby")
        super().__init__(*args, standby_pulse=standby_pulse, **kwargs)

    def start(self) -> bool:
        self.__enter__()
        return self.on

    def stop(self) -> None:
        self.__exit__()
